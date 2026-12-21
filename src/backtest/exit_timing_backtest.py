"""
Exit Timing Backtest — H2 from PLAN.md Open Hypotheses

Tests whether a dynamic exit outperforms the static Trail-25.

Variants (entries unchanged, only exit logic differs):

  V0  Trail-25 from entry                      (baseline)
  V1  Trail-35 when trade up >50% AND held >30d (give proven winners more room)
  V2  Trail-25 + early exit when weekly reserve
      change < -5% for 2 consecutive weeks       (inflow reversal = exit early)
  V3  RS-conditional trail:
      subnet RS(7d) > 0% → trail = 30%
      subnet RS(7d) ≤ 0% → trail = 20%           (tighten when losing relative strength)
  V4  Score-decay trail: if score drops to < 45
      at a weekly checkpoint → tighten to 15%    (fundamentals weakening)
  V5  V2 + V3 combined

Key question per variant: does it hold winners longer AND exit losers sooner?
Track: avg hold days (winners vs losers), P&L, Sharpe.

Usage:
  python -m src.backtest.exit_timing_backtest
  python -m src.backtest.exit_timing_backtest --db-host localhost
"""

from __future__ import annotations

import argparse
import logging
import math
import os
import sys
from pathlib import Path

import pandas as pd
from sqlalchemy import create_engine

from src.backtest.hybrid_backtest import (
    build_buckets, load_prices, load_reserves, load_scores,
)
from src.backtest.strategy_c1_backtest import build_strategy_c1
from src.backtest.macro_filter_backtest import build_index
from src.backtest.relative_strength_backtest import _pct_change

log = logging.getLogger(__name__)
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
    stream=sys.stdout,
)

POOL_EXIT_MAX = 150_000.0
BASE_TRAIL    = 0.25
OUTPUT_DIR    = Path("data/backtest")

_DTAO_LAUNCH   = pd.Timestamp("2025-02-14")
_BLOCKS_PER_W  = 7_200 * 7


# ── Score lookup ───────────────────────────────────────────────────────────────

def _build_score_lookup(scores: pd.DataFrame) -> dict[tuple, float]:
    lk: dict[tuple, float] = {}
    for _, row in scores.iterrows():
        lk[(row["checkpoint_date"], int(row["netuid"]))] = float(row["parabolic_score"] or 0)
    return lk


def _score_at_date(lookup: dict, date: pd.Timestamp, netuid: int) -> float | None:
    for delta in range(14):
        d = date - pd.Timedelta(days=delta)
        if (d, netuid) in lookup:
            return lookup[(d, netuid)]
    return None


# ── Exit variants ─────────────────────────────────────────────────────────────

def _sim_v0(price_s, res_s, **_) -> dict:
    """V0 — Trail-25 from entry (baseline)."""
    return _run_trail(price_s, res_s, trail_pct=BASE_TRAIL)


def _sim_v1(price_s, res_s, **_) -> dict:
    """V1 — Trail-25 → Trail-35 when up >50% AND held >30d."""
    ep = float(price_s.iloc[0])
    trail_high = ep
    trail_pct  = BASE_TRAIL
    for i in range(len(price_s)):
        price = float(price_s.iloc[i])
        if price <= 0 or math.isnan(price):
            continue
        res = float(res_s.iloc[i]) if i < len(res_s) else 0.0
        if res > POOL_EXIT_MAX:
            return _make_result(price_s.index[i], price, ep, i, "POOL_EXIT")
        # Widen trail once proven winner
        if i >= 30 and price >= ep * 1.50:
            trail_pct = 0.35
        if price > trail_high:
            trail_high = price
        if price <= trail_high * (1 - trail_pct):
            return _make_result(price_s.index[i], price, ep, i, "TRAIL_STOP")
    return _make_result(price_s.index[-1], float(price_s.iloc[-1]), ep, len(price_s) - 1, "STILL_OPEN")


def _sim_v2(price_s, res_s, **_) -> dict:
    """V2 — Trail-25 + exit when weekly reserve change < -5% for 2 consecutive weeks."""
    ep = float(price_s.iloc[0])
    trail_high = ep
    trail_stop = ep * (1 - BASE_TRAIL)
    consecutive_outflow_weeks = 0
    last_week_res = None

    for i in range(len(price_s)):
        price = float(price_s.iloc[i])
        if price <= 0 or math.isnan(price):
            continue
        res = float(res_s.iloc[i]) if i < len(res_s) else 0.0
        if res > POOL_EXIT_MAX:
            return _make_result(price_s.index[i], price, ep, i, "POOL_EXIT")

        # Weekly reserve check (every 7 days)
        if i > 0 and i % 7 == 0:
            if last_week_res is not None and last_week_res > 0:
                weekly_chg = (res - last_week_res) / last_week_res * 100
                if weekly_chg < -5.0:
                    consecutive_outflow_weeks += 1
                else:
                    consecutive_outflow_weeks = 0
            last_week_res = res
            if consecutive_outflow_weeks >= 2:
                return _make_result(price_s.index[i], price, ep, i, "OUTFLOW_EXIT")

        if price > trail_high:
            trail_high = price
            trail_stop = price * (1 - BASE_TRAIL)
        if price <= trail_stop:
            return _make_result(price_s.index[i], price, ep, i, "TRAIL_STOP")

    return _make_result(price_s.index[-1], float(price_s.iloc[-1]), ep, len(price_s) - 1, "STILL_OPEN")


def _sim_v3(price_s, res_s, index: pd.Series, netuid: int, **_) -> dict:
    """V3 — RS-conditional trail: wider when outperforming, tighter when not."""
    ep = float(price_s.iloc[0])
    trail_high = ep

    for i in range(len(price_s)):
        price = float(price_s.iloc[i])
        if price <= 0 or math.isnan(price):
            continue
        res = float(res_s.iloc[i]) if i < len(res_s) else 0.0
        if res > POOL_EXIT_MAX:
            return _make_result(price_s.index[i], price, ep, i, "POOL_EXIT")

        # Compute RS at current date (only update weekly to avoid noise)
        date = price_s.index[i]
        if i % 7 == 0:
            subnet_chg = _pct_change(price_s.loc[:date], date, 7)
            eco_chg    = _pct_change(index, date, 7)
            if subnet_chg is not None and eco_chg is not None:
                rs = subnet_chg - eco_chg
                trail_pct = 0.20 if rs <= 0 else 0.30
            else:
                trail_pct = BASE_TRAIL
        else:
            trail_pct = BASE_TRAIL if i < 7 else trail_pct  # use last computed

        if price > trail_high:
            trail_high = price
        if price <= trail_high * (1 - trail_pct):
            return _make_result(price_s.index[i], price, ep, i, "TRAIL_STOP")

    return _make_result(price_s.index[-1], float(price_s.iloc[-1]), ep, len(price_s) - 1, "STILL_OPEN")


def _sim_v4(price_s, res_s, score_lookup: dict, netuid: int, **_) -> dict:
    """V4 — Trail-25 + tighten to 15% if score drops < 45 at weekly checkpoint."""
    ep = float(price_s.iloc[0])
    trail_high = ep
    trail_pct  = BASE_TRAIL

    for i in range(len(price_s)):
        price = float(price_s.iloc[i])
        if price <= 0 or math.isnan(price):
            continue
        res = float(res_s.iloc[i]) if i < len(res_s) else 0.0
        if res > POOL_EXIT_MAX:
            return _make_result(price_s.index[i], price, ep, i, "POOL_EXIT")

        # Check score at weekly intervals
        if i > 0 and i % 7 == 0:
            date  = price_s.index[i]
            score = _score_at_date(score_lookup, date, netuid)
            if score is not None and score < 45:
                trail_pct = 0.15

        if price > trail_high:
            trail_high = price
        if price <= trail_high * (1 - trail_pct):
            return _make_result(price_s.index[i], price, ep, i, "TRAIL_STOP")

    return _make_result(price_s.index[-1], float(price_s.iloc[-1]), ep, len(price_s) - 1, "STILL_OPEN")


def _sim_v5(price_s, res_s, index: pd.Series, netuid: int, **_) -> dict:
    """V5 — V2 + V3 combined: outflow early exit OR RS-conditional trail."""
    ep = float(price_s.iloc[0])
    trail_high = ep
    trail_pct  = BASE_TRAIL
    consecutive_outflow_weeks = 0
    last_week_res = None

    for i in range(len(price_s)):
        price = float(price_s.iloc[i])
        if price <= 0 or math.isnan(price):
            continue
        res = float(res_s.iloc[i]) if i < len(res_s) else 0.0
        if res > POOL_EXIT_MAX:
            return _make_result(price_s.index[i], price, ep, i, "POOL_EXIT")

        date = price_s.index[i]

        if i > 0 and i % 7 == 0:
            # Reserve outflow check
            if last_week_res is not None and last_week_res > 0:
                weekly_chg = (res - last_week_res) / last_week_res * 100
                if weekly_chg < -5.0:
                    consecutive_outflow_weeks += 1
                else:
                    consecutive_outflow_weeks = 0
            last_week_res = res
            if consecutive_outflow_weeks >= 2:
                return _make_result(price_s.index[i], price, ep, i, "OUTFLOW_EXIT")

            # RS-conditional trail
            subnet_chg = _pct_change(price_s.loc[:date], date, 7)
            eco_chg    = _pct_change(index, date, 7)
            if subnet_chg is not None and eco_chg is not None:
                rs = subnet_chg - eco_chg
                trail_pct = 0.20 if rs <= 0 else 0.30
            else:
                trail_pct = BASE_TRAIL

        if price > trail_high:
            trail_high = price
        if price <= trail_high * (1 - trail_pct):
            return _make_result(price_s.index[i], price, ep, i, "TRAIL_STOP")

    return _make_result(price_s.index[-1], float(price_s.iloc[-1]), ep, len(price_s) - 1, "STILL_OPEN")


def _run_trail(price_s, res_s, trail_pct=0.25) -> dict:
    ep = float(price_s.iloc[0])
    trail_high = ep
    for i in range(len(price_s)):
        price = float(price_s.iloc[i])
        if price <= 0 or math.isnan(price):
            continue
        res = float(res_s.iloc[i]) if i < len(res_s) else 0.0
        if res > POOL_EXIT_MAX:
            return _make_result(price_s.index[i], price, ep, i, "POOL_EXIT")
        if price > trail_high:
            trail_high = price
        if price <= trail_high * (1 - trail_pct):
            return _make_result(price_s.index[i], price, ep, i, "TRAIL_STOP")
    return _make_result(price_s.index[-1], float(price_s.iloc[-1]), ep, len(price_s) - 1, "STILL_OPEN")


def _make_result(exit_date: pd.Timestamp, price: float, entry: float, days: int, reason: str) -> dict:
    return {
        "exit_date":   str(exit_date.date()) if hasattr(exit_date, "date") else str(exit_date),
        "exit_price":  price,
        "pnl_pct":     (price / entry - 1) * 100 if entry > 0 else 0.0,
        "days_held":   days,
        "exit_reason": reason,
    }


# ── Statistics ────────────────────────────────────────────────────────────────

def _stats(results: list[dict]) -> dict:
    if not results:
        return {"n": 0, "win_rate": 0.0, "total": 0.0, "avg_win": 0.0,
                "avg_loss": 0.0, "sharpe": None, "avg_days_w": 0.0, "avg_days_l": 0.0}
    pnls   = [r["pnl_pct"] for r in results]
    n      = len(pnls)
    wins   = [r for r in results if r["pnl_pct"] > 0]
    losses = [r for r in results if r["pnl_pct"] <= 0]
    mean   = sum(pnls) / n
    std    = math.sqrt(sum((p - mean) ** 2 for p in pnls) / max(n - 1, 1))
    return {
        "n":          n,
        "win_rate":   len(wins) / n * 100,
        "total":      sum(pnls),
        "avg_win":    sum(r["pnl_pct"] for r in wins)   / len(wins)   if wins   else 0.0,
        "avg_loss":   sum(r["pnl_pct"] for r in losses) / len(losses) if losses else 0.0,
        "sharpe":     mean / std if std > 0 else None,
        "avg_days_w": sum(r["days_held"] for r in wins)   / len(wins)   if wins   else 0.0,
        "avg_days_l": sum(r["days_held"] for r in losses) / len(losses) if losses else 0.0,
    }


# ── Main ──────────────────────────────────────────────────────────────────────

VARIANTS = [
    ("V0", "Trail-25 from entry (baseline)         ", _sim_v0),
    ("V1", "Trail-35 when up >50% AND held >30d    ", _sim_v1),
    ("V2", "Trail-25 + outflow early exit          ", _sim_v2),
    ("V3", "RS-conditional trail (30%/20%)         ", _sim_v3),
    ("V4", "Trail-25 + score-decay tighten to 15%  ", _sim_v4),
    ("V5", "V2 + V3 combined                       ", _sim_v5),
]


def run(
    db_host: str = "localhost",
    db_port: int = 5432,
    db_user: str = "tao",
    db_pass: str = "",
    db_name: str = "tao_fund",
) -> None:
    eng = create_engine(
        f"postgresql://{db_user}:{db_pass}@{db_host}:{db_port}/{db_name}",
        pool_pre_ping=True,
    )

    log.info("Loading data…")
    prices   = load_prices(eng)
    reserves = load_reserves(eng, prices.index)
    scores   = load_scores(eng)
    score_lk = _build_score_lookup(scores)
    log.info("Prices: %d days × %d subnets", len(prices), len(prices.columns))

    log.info("Building ecosystem index…")
    index = build_index(prices)

    log.info("Building entry signals…")
    entries_A, entries_N2 = build_buckets(scores, prices, reserves)
    entries_c1 = build_strategy_c1(prices, reserves)

    signals = (
        [{"date": d, "netuid": int(n), "strategy": "A"}
         for (d, n), v in entries_A.stack().items() if v] +
        [{"date": d, "netuid": int(n), "strategy": "N2"}
         for (d, n), v in entries_N2.stack().items() if v] +
        [{"date": d, "netuid": int(n), "strategy": "C1"}
         for (d, n), v in entries_c1.stack().items() if v]
    )
    log.info("Signals: A=%d  N2=%d  C1=%d",
             sum(1 for s in signals if s["strategy"] == "A"),
             sum(1 for s in signals if s["strategy"] == "N2"),
             sum(1 for s in signals if s["strategy"] == "C1"))

    log.info("Simulating %d trades across %d variants…", len(signals), len(VARIANTS))

    trade_rows: list[dict] = []

    for sig in signals:
        date   = sig["date"]
        netuid = sig["netuid"]
        if netuid not in prices.columns:
            continue
        price_s = prices[netuid].loc[date:].ffill().dropna()
        if len(price_s) < 2:
            continue
        res_s = (
            reserves[netuid].reindex(price_s.index, method="ffill").fillna(0)
            if netuid in reserves.columns
            else pd.Series(0.0, index=price_s.index)
        )

        row = {
            "date":     str(date.date()) if hasattr(date, "date") else str(date),
            "netuid":   netuid,
            "strategy": sig["strategy"],
            "entry_price": round(float(price_s.iloc[0]), 8),
        }

        kwargs = {
            "index":        index,
            "netuid":       netuid,
            "score_lookup": score_lk,
        }

        for vkey, _label, sim_fn in VARIANTS:
            try:
                r = sim_fn(price_s, res_s, **kwargs)
            except Exception as e:
                r = {
                    "pnl_pct": 0.0,
                    "days_held": 0,
                    "exit_reason": f"ERROR:{e}",
                    "exit_date": row["date"],
                    "exit_price": row["entry_price"],
                }
            row[f"{vkey}_pnl"]    = round(r["pnl_pct"], 2)
            row[f"{vkey}_days"]   = r.get("days_held", 0)
            row[f"{vkey}_reason"] = r.get("exit_reason", "?")
            row[f"{vkey}_exit_date"] = r.get("exit_date")
            row[f"{vkey}_exit_price"] = round(float(r["exit_price"]), 8) if r.get("exit_price") is not None else None

        trade_rows.append(row)

    log.info("Done. %d trades simulated.", len(trade_rows))

    # ── Print results ──────────────────────────────────────────────────────────
    strategies_to_test = [
        ("A",    [r for r in trade_rows if r["strategy"] == "A"]),
        ("N2",   [r for r in trade_rows if r["strategy"] == "N2"]),
        ("A+N2", [r for r in trade_rows if r["strategy"] in ("A","N2")]),
        ("C1",   [r for r in trade_rows if r["strategy"] == "C1"]),
        ("ALL",  trade_rows),
    ]

    for strat_name, base_rows in strategies_to_test:
        if not base_rows:
            continue

        print(f"\n{'═' * 115}")
        print(f"  STRATEGY {strat_name}  ({len(base_rows)} trades)")
        print(f"{'═' * 115}")
        print(f"  {'Variant':<42} {'Trades':>6} {'WinRate':>8} {'TotalPnL%':>11} "
              f"{'AvgWin%':>8} {'AvgLoss%':>9} {'Sharpe':>8} "
              f"{'AvgDays W':>10} {'AvgDays L':>10} {'ΔSharpe':>9}")
        print("  " + "─" * 113)

        baseline_sharpe = None

        for vkey, label, _fn in VARIANTS:
            results = [{"pnl_pct": r[f"{vkey}_pnl"], "days_held": r[f"{vkey}_days"]}
                       for r in base_rows]
            s = _stats(results)
            sh_s = f"{s['sharpe']:.3f}" if s["sharpe"] else "  n/a"

            if baseline_sharpe is None:
                baseline_sharpe = s["sharpe"] or 0.0
                delta_s = "    —"
                flag    = ""
            else:
                delta = (s["sharpe"] or 0) - baseline_sharpe
                delta_s = f"{delta:>+.3f}"
                flag = " ◀ BETTER" if (s["sharpe"] or 0) > baseline_sharpe else ""

            print(
                f"  {vkey} {label:<40} {s['n']:>6} {s['win_rate']:>7.1f}%"
                f" {s['total']:>+11.0f} {s['avg_win']:>+8.1f} {s['avg_loss']:>+9.1f}"
                f" {sh_s:>8} {s['avg_days_w']:>10.1f} {s['avg_days_l']:>10.1f}"
                f" {delta_s:>9}{flag}"
            )

        # Exit reason breakdown for this strategy
        print(f"\n  Exit reason breakdown:")
        for vkey, label, _ in VARIANTS:
            reasons: dict[str, int] = {}
            for r in base_rows:
                reasons[r[f"{vkey}_reason"]] = reasons.get(r[f"{vkey}_reason"], 0) + 1
            parts = "  ".join(f"{k}:{v}" for k, v in sorted(reasons.items()))
            print(f"    {vkey}: {parts}")

    # ── Save ──────────────────────────────────────────────────────────────────
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    out_path = OUTPUT_DIR / "exit_timing_backtest.csv"
    pd.DataFrame(trade_rows).to_csv(out_path, index=False)
    log.info("Trade-level data saved to %s", out_path)


def main() -> None:
    parser = argparse.ArgumentParser(description="Test dynamic exit timing variants")
    parser.add_argument("--db-host", default="localhost")
    parser.add_argument("--db-port", type=int, default=5432)
    parser.add_argument("--db-user", default="tao")
    parser.add_argument("--db-name", default="tao_fund")
    args = parser.parse_args()
    run(
        db_host=args.db_host, db_port=args.db_port,
        db_user=args.db_user,
        db_pass=os.environ.get("POSTGRES_PASSWORD", ""),
        db_name=args.db_name,
    )


if __name__ == "__main__":
    main()
