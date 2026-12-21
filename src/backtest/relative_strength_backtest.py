"""
Relative Strength Filter Backtest

Hypothesis (from Finding 5 in PLAN.md):
  Winners are outliers fighting the macro trend. Losers are subnets riding a
  temporary broad wave. The discriminating feature is RELATIVE PERFORMANCE:
  does this subnet outperform the ecosystem index at entry?

Filter:
  At entry date, compute:
    relative_strength = subnet_Nd_return - ecosystem_Nd_return

  Only enter when relative_strength > threshold.
  Variants: windows 3d/7d/14d, thresholds 0%/3%/5%/10%/15%

Exit: Trail-25 unchanged (only entry gate changes).

Applies to: A, N2, C1 (all strategies).

Usage:
  python -m src.backtest.relative_strength_backtest
  python -m src.backtest.relative_strength_backtest --db-host localhost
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
    build_buckets,
    load_prices,
    load_reserves,
    load_scores,
)
from src.backtest.strategy_c1_backtest import build_strategy_c1
from src.backtest.macro_filter_backtest import build_index

log = logging.getLogger(__name__)
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
    stream=sys.stdout,
)

TRAIL_STOP    = 0.25
POOL_EXIT_MAX = 150_000.0
OUTPUT_DIR    = Path("data/backtest")

# (key, label, window_days, min_rs_pct)
# min_rs_pct = minimum outperformance of subnet vs ecosystem index required
FILTERS: list[tuple[str, str, int, float | None]] = [
    ("no_filter", "No filter (baseline)          ", 7,  None ),
    ("rs7_any",   "RS(7d)  > −∞  (subnet data ok)", 7,  -999 ),  # just require data exists
    ("rs7_0",     "RS(7d)  > 0%  outperform       ", 7,  0.0  ),
    ("rs7_3",     "RS(7d)  > 3%  outperform       ", 7,  3.0  ),
    ("rs7_5",     "RS(7d)  > 5%  outperform       ", 7,  5.0  ),
    ("rs7_10",    "RS(7d)  > 10% outperform       ", 7,  10.0 ),
    ("rs7_15",    "RS(7d)  > 15% outperform       ", 7,  15.0 ),
    ("rs14_0",    "RS(14d) > 0%  outperform       ", 14, 0.0  ),
    ("rs14_5",    "RS(14d) > 5%  outperform       ", 14, 5.0  ),
    ("rs14_10",   "RS(14d) > 10% outperform       ", 14, 10.0 ),
    ("rs3_0",     "RS(3d)  > 0%  outperform       ", 3,  0.0  ),
    ("rs3_5",     "RS(3d)  > 5%  outperform       ", 3,  5.0  ),
    ("rs3_10",    "RS(3d)  > 10% outperform       ", 3,  10.0 ),
]


# ── Helpers ───────────────────────────────────────────────────────────────────

def _pct_change(series: pd.Series, date: pd.Timestamp, window: int) -> float | None:
    """% change from (date - window_days) to date. Returns None if insufficient data."""
    avail = series.dropna()
    now_vals = avail.loc[:date]
    if now_vals.empty:
        return None
    now = float(now_vals.iloc[-1])
    past_date = date - pd.Timedelta(days=window)
    past_vals = avail.loc[:past_date]
    if past_vals.empty:
        return None
    past = float(past_vals.iloc[-1])
    if past <= 0:
        return None
    return (now - past) / past * 100


def _trail25(price_series: pd.Series, reserve_series: pd.Series) -> dict:
    if len(price_series) == 0:
        return {"pnl_pct": 0.0, "exit_reason": "NO_DATA"}
    ep = float(price_series.iloc[0])
    if ep <= 0 or math.isnan(ep):
        return {"pnl_pct": 0.0, "exit_reason": "NO_DATA"}
    trail_high = ep
    trail_stop = ep * (1 - TRAIL_STOP)
    for i in range(len(price_series)):
        price = float(price_series.iloc[i])
        if price <= 0 or math.isnan(price):
            continue
        res = float(reserve_series.iloc[i]) if i < len(reserve_series) else 0.0
        if res > POOL_EXIT_MAX:
            return {"pnl_pct": (price / ep - 1) * 100, "exit_reason": "POOL_EXIT"}
        if price > trail_high:
            trail_high = price
            trail_stop = price * (1 - TRAIL_STOP)
        if price <= trail_stop:
            return {"pnl_pct": (price / ep - 1) * 100, "exit_reason": "TRAIL_STOP"}
    last = float(price_series.iloc[-1])
    return {"pnl_pct": (last / ep - 1) * 100, "exit_reason": "STILL_OPEN"}


def _stats(pnls: list[float]) -> dict:
    if not pnls:
        return {"n": 0, "win_rate": 0.0, "total": 0.0,
                "avg_win": 0.0, "avg_loss": 0.0, "sharpe": None, "median": 0.0}
    n      = len(pnls)
    wins   = [p for p in pnls if p > 0]
    losses = [p for p in pnls if p <= 0]
    mean   = sum(pnls) / n
    std    = math.sqrt(sum((p - mean) ** 2 for p in pnls) / max(n - 1, 1))
    return {
        "n":        n,
        "win_rate": len(wins) / n * 100,
        "total":    sum(pnls),
        "avg_win":  sum(wins)   / len(wins)   if wins   else 0.0,
        "avg_loss": sum(losses) / len(losses) if losses else 0.0,
        "sharpe":   mean / std if std > 0 else None,
        "median":   sorted(pnls)[n // 2],
    }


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

    log.info("Computing relative strength and simulating trades…")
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
        result = _trail25(price_s, res_s)

        # Compute relative strength for all windows
        subnet_series = prices[netuid].dropna()
        rs = {}
        for window in (3, 7, 14):
            subnet_chg = _pct_change(subnet_series, date, window)
            eco_chg    = _pct_change(index, date, window)
            if subnet_chg is not None and eco_chg is not None:
                rs[window] = round(subnet_chg - eco_chg, 2)
            else:
                rs[window] = None

        rows.append({
            "date":        str(date.date()) if hasattr(date, "date") else str(date),
            "netuid":      netuid,
            "strategy":    sig["strategy"],
            "pnl_pct":     round(result["pnl_pct"], 2),
            "exit_reason": result["exit_reason"],
            "rs3":         rs[3],
            "rs7":         rs[7],
            "rs14":        rs[14],
        })

    log.info("Simulated %d trades.", len(rows))

    # ── Print comparison by strategy ──────────────────────────────────────────
    strategies_to_test = [
        ("A",    [r for r in rows if r["strategy"] == "A"]),
        ("N2",   [r for r in rows if r["strategy"] == "N2"]),
        ("A+N2", [r for r in rows if r["strategy"] in ("A", "N2")]),
        ("C1",   [r for r in rows if r["strategy"] == "C1"]),
        ("ALL",  rows),
    ]

    best_overall: list[tuple] = []  # (strat, filter_label, stats, n_filtered)

    for strat_name, base_rows in strategies_to_test:
        if not base_rows:
            continue
        base_s = _stats([r["pnl_pct"] for r in base_rows])
        base_sh = f"{base_s['sharpe']:.3f}" if base_s["sharpe"] else "n/a"

        print(f"\n{'═' * 105}")
        print(f"  STRATEGY {strat_name}  —  {len(base_rows)} signals  "
              f"(baseline: WR={base_s['win_rate']:.1f}%  "
              f"total={base_s['total']:+.0f}%  sharpe={base_sh})")
        print(f"{'═' * 105}")
        print(f"  {'Filter':<35} {'Kept':>5} {'Filt':>5} "
              f"{'WinRate':>8} {'TotalPnL%':>11} {'AvgWin%':>8} {'AvgLoss%':>9} "
              f"{'Median%':>8} {'Sharpe':>8} {'ΔSharpe':>9} {'ΔPnL':>10}")
        print("─" * 105)

        best_sharpe   = base_s["sharpe"] or 0.0
        best_for_strat = None

        for fkey, label, window, min_rs in FILTERS:
            rs_col = f"rs{window}"

            if min_rs is None:
                filtered = base_rows
            elif min_rs == -999:
                filtered = [r for r in base_rows if r[rs_col] is not None]
            else:
                filtered = [r for r in base_rows if r[rs_col] is not None and r[rs_col] >= min_rs]

            removed = len(base_rows) - len(filtered)
            s = _stats([r["pnl_pct"] for r in filtered])

            sh_s = f"{s['sharpe']:.3f}" if s["sharpe"] else "  n/a"
            delta_sh = (s["sharpe"] or 0) - (base_s["sharpe"] or 0)
            delta_sh_s = f"{delta_sh:>+.3f}"
            delta_pnl  = s["total"] - base_s["total"]

            flag = ""
            if s["sharpe"] and s["sharpe"] > best_sharpe and fkey != "no_filter":
                flag = " ◀ BEST"
                best_sharpe    = s["sharpe"]
                best_for_strat = (strat_name, label.strip(), s, removed, len(base_rows))

            print(
                f"  {label:<35} {s['n']:>5} {removed:>5}"
                f" {s['win_rate']:>7.1f}% {s['total']:>+11.0f}"
                f" {s['avg_win']:>+8.1f} {s['avg_loss']:>+9.1f}"
                f" {s['median']:>+8.1f} {sh_s:>8} {delta_sh_s:>9} {delta_pnl:>+10.0f}{flag}"
            )

        print("─" * 105)

        if best_for_strat:
            sn, fl, bs, rm, total = best_for_strat
            bs_sh = f"{bs['sharpe']:.3f}" if bs["sharpe"] else "n/a"
            print(f"\n  Best for {sn}: {fl}")
            print(f"    Kept {total - rm}/{total}  WR={bs['win_rate']:.1f}%  "
                  f"total={bs['total']:+.0f}%  avg_win={bs['avg_win']:+.1f}%  "
                  f"avg_loss={bs['avg_loss']:+.1f}%  sharpe={bs_sh}")
            best_overall.append(best_for_strat)

    # ── RS distribution: winners vs losers ────────────────────────────────────
    print(f"\n{'═' * 80}")
    print("  RELATIVE STRENGTH AT ENTRY: winner vs loser distribution (7d window)")
    print(f"{'═' * 80}")

    winners_rs = [r["rs7"] for r in rows if r["pnl_pct"] > 0  and r["rs7"] is not None]
    losers_rs  = [r["rs7"] for r in rows if r["pnl_pct"] <= 0 and r["rs7"] is not None]

    def _pct_above(vals, thr):
        return sum(1 for v in vals if v >= thr) / len(vals) * 100 if vals else 0

    print(f"\n  {'Threshold':<20} {'Winners (n={})'.format(len(winners_rs)):>18} "
          f"{'Losers (n={})'.format(len(losers_rs)):>18}")
    for thr in [-10, -5, 0, 5, 10, 15, 20]:
        wp = _pct_above(winners_rs, thr)
        lp = _pct_above(losers_rs,  thr)
        diff = wp - lp
        flag = " ◀ discriminating" if abs(diff) >= 5 else ""
        print(f"  RS(7d) >= {thr:>4}%       {wp:>16.1f}%  {lp:>16.1f}%  "
              f"(Δ{diff:>+.1f}pp){flag}")

    w_med = sorted(winners_rs)[len(winners_rs) // 2] if winners_rs else 0
    l_med = sorted(losers_rs)[len(losers_rs)  // 2] if losers_rs  else 0
    w_mean = sum(winners_rs) / len(winners_rs) if winners_rs else 0
    l_mean = sum(losers_rs)  / len(losers_rs)  if losers_rs  else 0
    print(f"\n  Median RS(7d):  winners {w_med:+.1f}%   losers {l_med:+.1f}%   Δ={w_med - l_med:+.1f}pp")
    print(f"  Mean RS(7d):    winners {w_mean:+.1f}%   losers {l_mean:+.1f}%   Δ={w_mean - l_mean:+.1f}pp")

    # Per-strategy RS distribution
    print(f"\n  Per-strategy median RS(7d) at entry:")
    for strat in ["A", "N2", "C1"]:
        sw = [r["rs7"] for r in rows if r["strategy"] == strat and r["pnl_pct"] > 0  and r["rs7"] is not None]
        sl = [r["rs7"] for r in rows if r["strategy"] == strat and r["pnl_pct"] <= 0 and r["rs7"] is not None]
        mw = sorted(sw)[len(sw) // 2] if sw else 0
        ml = sorted(sl)[len(sl) // 2] if sl else 0
        print(f"  {strat}: winners {mw:+.1f}% (n={len(sw)})   losers {ml:+.1f}% (n={len(sl)})   Δ={mw - ml:+.1f}pp")

    # ── Summary ───────────────────────────────────────────────────────────────
    print(f"\n{'═' * 80}")
    print("  SUMMARY — best relative-strength filter per strategy")
    print(f"{'═' * 80}")
    print(f"  {'Strat':<8} {'Filter':<35} {'Kept':>5}/{'{Total}':>7} "
          f"{'WinRate':>8} {'TotalPnL%':>11} {'Sharpe':>8} {'ΔSharpe':>9}")
    print("─" * 80)
    for sn, fl, bs, rm, total in best_overall:
        bs_sh = f"{bs['sharpe']:.3f}" if bs["sharpe"] else "n/a"
        base_sh_val = _stats([r["pnl_pct"] for r in rows
                               if (sn == "ALL" or
                                   (sn == "A+N2" and r["strategy"] in ("A","N2")) or
                                   r["strategy"] == sn)])["sharpe"] or 0
        dsh = (bs["sharpe"] or 0) - base_sh_val
        print(f"  {sn:<8} {fl:<35} {total-rm:>5}/{total:>7}"
              f" {bs['win_rate']:>7.1f}% {bs['total']:>+11.0f} {bs_sh:>8} {dsh:>+9.3f}")
    print(f"{'═' * 80}")

    # ── Save ──────────────────────────────────────────────────────────────────
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    out_path = OUTPUT_DIR / "relative_strength_backtest.csv"
    pd.DataFrame(rows).to_csv(out_path, index=False)
    log.info("Trade-level data saved to %s", out_path)


def main() -> None:
    parser = argparse.ArgumentParser(description="Test relative strength as entry filter")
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
