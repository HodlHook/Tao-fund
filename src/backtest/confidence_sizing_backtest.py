"""
Confidence Sizing Backtest — H1 from PLAN.md Open Hypotheses

Tests whether sizing positions by a composite signal-confidence score
improves Sharpe without sacrificing total PnL.

Confidence score (0–5 points, one per factor):
  1. Parabolic score magnitude   : score ≥ 62 → +1 pt
  2. Floor proximity (C1 only)   : entry ≤ 10% above EMA floor → +1 pt
  3. RS(7d) sweet spot           : 0% ≤ RS < 8% → +1 pt (moderate, not extreme)
  4. Consensus validators ≥ 2    : T1 validators already staked → +1 pt
  5. Reserve build pattern       : 14d growth > 7d growth → +1 pt (sustained, not spike)

Position size by confidence:
  0–1 pts → 0.5× TAO
  2–3 pts → 1.0× TAO
  4–5 pts → 1.5× TAO

Pre-step: per-factor correlation with trade outcome is printed first.
If no individual factor correlates, the composite won't either.

Usage:
  python -m src.backtest.confidence_sizing_backtest
  python -m src.backtest.confidence_sizing_backtest --db-host localhost
"""

from __future__ import annotations

import argparse
import logging
import math
import os
import sys
from pathlib import Path

import pandas as pd
from sqlalchemy import create_engine, text

from src.backtest.hybrid_backtest import (
    build_buckets, load_prices, load_reserves, load_scores,
)
from src.backtest.strategy_c1_backtest import build_strategy_c1, _ema_floor
from src.backtest.macro_filter_backtest import build_index
from src.backtest.relative_strength_backtest import _pct_change

log = logging.getLogger(__name__)
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
    stream=sys.stdout,
)

TRAIL_STOP    = 0.25
POOL_EXIT_MAX = 150_000.0
BASE_TAO      = 1.0   # base position size
OUTPUT_DIR    = Path("data/backtest")

SIZING_TIERS = [
    ("flat_1x",  "Flat 1.0× (baseline)",   {0: 1.0, 1: 1.0, 2: 1.0, 3: 1.0, 4: 1.0, 5: 1.0}),
    ("tier2",    "2-tier 0.5/1.5×",         {0: 0.5, 1: 0.5, 2: 0.5, 3: 1.5, 4: 1.5, 5: 1.5}),
    ("tier3",    "3-tier 0.5/1.0/1.5×",     {0: 0.5, 1: 0.5, 2: 1.0, 3: 1.0, 4: 1.5, 5: 1.5}),
    ("linear",   "Linear 0.5→1.5×",         {0: 0.5, 1: 0.7, 2: 0.9, 3: 1.1, 4: 1.3, 5: 1.5}),
    ("consensus","Consensus only 0.75/1.5×", None),  # special: only uses consensus factor
]


# ── Trail-25 ──────────────────────────────────────────────────────────────────

def _trail25(price_s: pd.Series, res_s: pd.Series, position_tao: float) -> dict:
    if len(price_s) == 0:
        return {"pnl_pct": 0.0, "pnl_tao": 0.0, "exit_reason": "NO_DATA"}
    ep = float(price_s.iloc[0])
    if ep <= 0 or math.isnan(ep):
        return {"pnl_pct": 0.0, "pnl_tao": 0.0, "exit_reason": "NO_DATA"}
    trail_high = ep
    trail_stop = ep * (1 - TRAIL_STOP)
    for i in range(len(price_s)):
        price = float(price_s.iloc[i])
        if price <= 0 or math.isnan(price):
            continue
        res = float(res_s.iloc[i]) if i < len(res_s) else 0.0
        if res > POOL_EXIT_MAX:
            pct = (price / ep - 1) * 100
            return {"pnl_pct": pct, "pnl_tao": pct / 100 * position_tao, "exit_reason": "POOL_EXIT"}
        if price > trail_high:
            trail_high = price
            trail_stop = price * (1 - TRAIL_STOP)
        if price <= trail_stop:
            pct = (price / ep - 1) * 100
            return {"pnl_pct": pct, "pnl_tao": pct / 100 * position_tao, "exit_reason": "TRAIL_STOP"}
    last = float(price_s.iloc[-1])
    pct = (last / ep - 1) * 100
    return {"pnl_pct": pct, "pnl_tao": pct / 100 * position_tao, "exit_reason": "STILL_OPEN"}


# ── Confidence factor computation ─────────────────────────────────────────────

def _factor_score_magnitude(parabolic_score: float) -> int:
    return 1 if parabolic_score >= 62 else 0


def _factor_floor_proximity(prices: pd.DataFrame, netuid: int, date: pd.Timestamp) -> int:
    """For C1: entry ≤ 10% above EMA floor. For A/N2: always 0 (not applicable)."""
    if netuid not in prices.columns:
        return 0
    p = prices[netuid].dropna()
    idx = p.index.get_loc(date) if date in p.index else None
    if idx is None or idx < 40:
        return 0
    floor = _ema_floor(p, idx)
    if floor is None or floor <= 0:
        return 0
    entry_price = float(p.iloc[idx])
    pct_above = (entry_price - floor) / floor * 100
    return 1 if 0 <= pct_above <= 10 else 0


def _factor_rs_sweet_spot(prices: pd.DataFrame, index: pd.Series,
                           netuid: int, date: pd.Timestamp) -> int:
    """RS(7d) in [0%, 8%] = moderate outperformance."""
    if netuid not in prices.columns:
        return 0
    subnet_chg = _pct_change(prices[netuid].dropna(), date, 7)
    eco_chg    = _pct_change(index, date, 7)
    if subnet_chg is None or eco_chg is None:
        return 0
    rs = subnet_chg - eco_chg
    return 1 if 0.0 <= rs < 8.0 else 0


def _factor_consensus(consensus_by_netuid: dict[int, set], netuid: int,
                       date: pd.Timestamp) -> int:
    """T1 validators staked within the prior 30 days of this entry date."""
    if netuid not in consensus_by_netuid:
        return 0
    window_start = date - pd.Timedelta(days=30)
    return 1 if any(window_start <= d <= date for d in consensus_by_netuid[netuid]) else 0


def _factor_reserve_build(reserves: pd.DataFrame, netuid: int, date: pd.Timestamp) -> int:
    """14d reserve growth > 7d reserve growth (sustained build, not spike)."""
    if netuid not in reserves.columns:
        return 0
    rs = reserves[netuid].dropna()
    chg7  = _pct_change(rs, date, 7)
    chg14 = _pct_change(rs, date, 14)
    if chg7 is None or chg14 is None:
        return 0
    # Both positive AND 14d > 7d means the build is accelerating over longer timeframe
    return 1 if chg14 > 0 and chg14 > chg7 else 0


def _load_consensus_dates(eng) -> dict[int, set]:
    """Load consensus signal dates per netuid (tz-naive, date-only)."""
    with eng.connect() as conn:
        rows = conn.execute(text(
            "SELECT netuid, detected_at FROM consensus_signals WHERE validator_count >= 2"
        )).fetchall()
    result: dict[int, set] = {}
    for r in rows:
        netuid = r[0]
        if r[1] is None:
            continue
        dt = pd.Timestamp(r[1])
        if dt.tzinfo is not None:
            dt = dt.tz_convert("UTC").tz_localize(None)
        dt = dt.normalize()
        result.setdefault(netuid, set()).add(dt)
    return result


# ── Statistics ────────────────────────────────────────────────────────────────

def _stats(pnl_tao: list[float]) -> dict:
    if not pnl_tao:
        return {"n": 0, "win_rate": 0.0, "total": 0.0,
                "avg_win": 0.0, "avg_loss": 0.0, "sharpe": None}
    n      = len(pnl_tao)
    wins   = [p for p in pnl_tao if p > 0]
    losses = [p for p in pnl_tao if p <= 0]
    mean   = sum(pnl_tao) / n
    std    = math.sqrt(sum((p - mean) ** 2 for p in pnl_tao) / max(n - 1, 1))
    return {
        "n":        n,
        "win_rate": len(wins) / n * 100,
        "total":    sum(pnl_tao),
        "avg_win":  sum(wins)   / len(wins)   if wins   else 0.0,
        "avg_loss": sum(losses) / len(losses) if losses else 0.0,
        "sharpe":   mean / std if std > 0 else None,
    }


def _point_biserial(binary: list[int], continuous: list[float]) -> float:
    """Correlation between a binary factor and a continuous outcome."""
    n = len(binary)
    if n < 10:
        return 0.0
    group1 = [continuous[i] for i in range(n) if binary[i] == 1]
    group0 = [continuous[i] for i in range(n) if binary[i] == 0]
    if not group1 or not group0:
        return 0.0
    m1 = sum(group1) / len(group1)
    m0 = sum(group0) / len(group0)
    overall_std = math.sqrt(sum((x - sum(continuous)/n)**2 for x in continuous) / max(n-1, 1))
    if overall_std == 0:
        return 0.0
    return (m1 - m0) / overall_std * math.sqrt(len(group1) * len(group0) / n**2)


# ── Main ──────────────────────────────────────────────────────────────────────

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
    log.info("Prices: %d days × %d subnets", len(prices), len(prices.columns))

    log.info("Building ecosystem index…")
    index = build_index(prices)

    log.info("Loading consensus data…")
    consensus_dates = _load_consensus_dates(eng)
    log.info("Consensus signals for %d subnets", len(consensus_dates))

    log.info("Building entry signals…")
    entries_A, entries_N2 = build_buckets(scores, prices, reserves)
    entries_c1 = build_strategy_c1(prices, reserves)

    # Build score lookup: date × netuid → parabolic_score
    score_lookup: dict[tuple, float] = {}
    for _, row in scores.iterrows():
        cp_date = row["checkpoint_date"]
        nid     = int(row["netuid"])
        ps      = float(row["parabolic_score"] or 0)
        score_lookup[(cp_date, nid)] = ps

    def nearest_score(date: pd.Timestamp, netuid: int) -> float:
        # Walk back up to 14 days to find the nearest score checkpoint
        for delta in range(15):
            d = date - pd.Timedelta(days=delta)
            if (d, netuid) in score_lookup:
                return score_lookup[(d, netuid)]
        return 55.0  # fallback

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

    log.info("Computing confidence factors and simulating trades…")
    rows: list[dict] = []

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

        ps = nearest_score(date, netuid)

        f1 = _factor_score_magnitude(ps)
        f2 = _factor_floor_proximity(prices, netuid, date) if sig["strategy"] == "C1" else 0
        f3 = _factor_rs_sweet_spot(prices, index, netuid, date)
        f4 = _factor_consensus(consensus_dates, netuid, date)
        f5 = _factor_reserve_build(reserves, netuid, date)
        confidence = f1 + f2 + f3 + f4 + f5

        result = _trail25(price_s, res_s, BASE_TAO)

        rows.append({
            "date":        str(date.date()) if hasattr(date, "date") else str(date),
            "netuid":      netuid,
            "strategy":    sig["strategy"],
            "pnl_pct":     round(result["pnl_pct"], 2),
            "pnl_tao":     round(result["pnl_tao"], 4),
            "exit_reason": result["exit_reason"],
            "confidence":  confidence,
            "f1_score":    f1,
            "f2_floor":    f2,
            "f3_rs":       f3,
            "f4_consensus":f4,
            "f5_reserve":  f5,
            "parabolic_score": round(ps, 1),
        })

    log.info("Simulated %d trades.", len(rows))

    # ── Step 1: Per-factor correlation with outcome ────────────────────────────
    print(f"\n{'═' * 70}")
    print("  STEP 1 — PER-FACTOR CORRELATION WITH TRADE OUTCOME")
    print("  Point-biserial correlation: factor present (1) vs absent (0) vs pnl%")
    print(f"{'═' * 70}")

    factor_keys = [
        ("f1_score",     "Score ≥ 62"),
        ("f2_floor",     "Floor proximity ≤ 10% (C1 only)"),
        ("f3_rs",        "RS(7d) in sweet spot [0,8%)"),
        ("f4_consensus", "Consensus ≥ 2 T1 validators"),
        ("f5_reserve",   "Reserve build (14d > 7d)"),
    ]

    for fkey, fname in factor_keys:
        for strat in ["ALL", "A", "N2", "C1"]:
            subset = rows if strat == "ALL" else [r for r in rows if r["strategy"] == strat]
            binary = [r[fkey] for r in subset]
            pnls   = [r["pnl_pct"] for r in subset]
            n1 = sum(binary)
            n0 = len(binary) - n1
            corr = _point_biserial(binary, pnls)
            mean1 = sum(p for b, p in zip(binary, pnls) if b == 1) / max(n1, 1)
            mean0 = sum(p for b, p in zip(binary, pnls) if b == 0) / max(n0, 1)
            flag = " ◀ signal" if abs(corr) >= 0.05 else ""
            print(f"  {fname:<40} [{strat:>3}]  n1={n1:>4} n0={n0:>4}  "
                  f"mean(1)={mean1:>+7.1f}%  mean(0)={mean0:>+7.1f}%  "
                  f"corr={corr:>+.3f}{flag}")

    # ── Step 2: Sizing comparison ──────────────────────────────────────────────
    print(f"\n{'═' * 90}")
    print("  STEP 2 — SIZING VARIANTS COMPARISON")
    print("  Metric: Sharpe computed on per-trade PnL in TAO (not %).  "
          "Total PnL in TAO at BASE_TAO=1.0 equivalent.")
    print(f"{'═' * 90}")

    strategies_to_test = [
        ("A",    [r for r in rows if r["strategy"] == "A"]),
        ("N2",   [r for r in rows if r["strategy"] == "N2"]),
        ("A+N2", [r for r in rows if r["strategy"] in ("A", "N2")]),
        ("C1",   [r for r in rows if r["strategy"] == "C1"]),
        ("ALL",  rows),
    ]

    for strat_name, base_rows in strategies_to_test:
        if not base_rows:
            continue
        print(f"\n  Strategy {strat_name}  ({len(base_rows)} trades)")
        print(f"  {'Sizing':<35} {'Trades':>6} {'WinRate':>8} {'Total TAO':>10} "
              f"{'AvgWin':>8} {'AvgLoss':>9} {'Sharpe':>8}")
        print("  " + "─" * 88)

        baseline_sharpe = None

        for tier_key, tier_label, size_map in SIZING_TIERS:
            if tier_key == "consensus":
                sized_pnls = [
                    r["pnl_pct"] / 100 * (1.5 if r["f4_consensus"] == 1 else 0.75)
                    for r in base_rows
                ]
            else:
                sized_pnls = [
                    r["pnl_pct"] / 100 * size_map[r["confidence"]]
                    for r in base_rows
                ]

            s = _stats(sized_pnls)
            sh_s = f"{s['sharpe']:.3f}" if s["sharpe"] else "  n/a"
            if baseline_sharpe is None:
                baseline_sharpe = s["sharpe"] or 0.0
                flag = ""
            else:
                flag = " ◀ BETTER" if (s["sharpe"] or 0) > baseline_sharpe else ""

            print(
                f"  {tier_label:<35} {s['n']:>6} {s['win_rate']:>7.1f}%"
                f" {s['total']:>+10.3f} {s['avg_win']:>+8.3f} {s['avg_loss']:>+9.3f}"
                f" {sh_s:>8}{flag}"
            )

    # ── Step 3: Confidence score distribution ─────────────────────────────────
    print(f"\n{'═' * 70}")
    print("  STEP 3 — CONFIDENCE SCORE DISTRIBUTION vs OUTCOME")
    print(f"{'═' * 70}")
    print(f"  {'Score':>6} {'n':>5} {'Wins':>5} {'WinRate':>8} {'AvgPnL%':>9} {'MedianPnL%':>11}")
    print("  " + "─" * 55)
    for score in range(6):
        subset = [r for r in rows if r["confidence"] == score]
        if not subset:
            continue
        wins    = sum(1 for r in subset if r["pnl_pct"] > 0)
        pnls    = [r["pnl_pct"] for r in subset]
        avg_pnl = sum(pnls) / len(pnls)
        med_pnl = sorted(pnls)[len(pnls) // 2]
        print(f"  {score:>6} {len(subset):>5} {wins:>5} {wins/len(subset)*100:>7.1f}% "
              f"{avg_pnl:>+9.1f}% {med_pnl:>+11.1f}%")

    # ── Save ──────────────────────────────────────────────────────────────────
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    out_path = OUTPUT_DIR / "confidence_sizing_backtest.csv"
    pd.DataFrame(rows).to_csv(out_path, index=False)
    log.info("Trade-level data saved to %s", out_path)


def main() -> None:
    parser = argparse.ArgumentParser(description="Test confidence-based position sizing")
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
