"""
Reserve Filter Backtest — does requiring TAO reserve growth at entry improve results?

Current situation:
  Strategy A  : checks 30d price flat, NO reserve growth requirement
  Strategy N2 : no gates at all beyond score ≥50 and pool <50k
  Strategy C1 : already requires 7d pool growth > 5% (built into signal)

Hypothesis: fakeout entries (price jumps on no real inflow, then reverses) can be
filtered out by requiring that TAO reserve is visibly growing at the time of entry.

Filters tested (applied ON TOP of each strategy's existing conditions):
  At entry date, compute TAO reserve change over a lookback window:
    reserve_change = (reserve_today - reserve_N_days_ago) / reserve_N_days_ago * 100

  Variants:
    No filter      — current system, no reserve gate
    7d  change > 0%
    7d  change > 3%
    7d  change > 5%
    7d  change > 8%
    7d  change > 10%
    7d  change > 15%
    14d change > 5%
    14d change > 10%
    14d change > 15%
    3d  change > 3%
    3d  change > 5%
    Accelerating   — 7d change > 14d change (inflows speeding up)

Exit for all: Trail-25 from entry (unchanged — we're only varying the ENTRY filter).

Usage:
  python -m src.backtest.reserve_filter_backtest
  python -m src.backtest.reserve_filter_backtest --db-host localhost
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

log = logging.getLogger(__name__)
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
    stream=sys.stdout,
)

TRAIL_STOP    = 0.25
POOL_EXIT_MAX = 150_000.0
OUTPUT_DIR    = Path("data/backtest")

# (key, label, window_days, min_pct_change, accelerating)
# accelerating=True means require 7d_change > 14d_change (momentum increasing)
FILTERS: list[tuple[str, str, int | None, float | None, bool]] = [
    ("no_filter",    "No filter  (current system)    ", None, None,  False),
    ("r7_0",         "7d  reserve change > 0%         ",    7,  0.0,  False),
    ("r7_3",         "7d  reserve change > 3%         ",    7,  3.0,  False),
    ("r7_5",         "7d  reserve change > 5%         ",    7,  5.0,  False),
    ("r7_8",         "7d  reserve change > 8%         ",    7,  8.0,  False),
    ("r7_10",        "7d  reserve change > 10%        ",    7, 10.0,  False),
    ("r7_15",        "7d  reserve change > 15%        ",    7, 15.0,  False),
    ("r14_5",        "14d reserve change > 5%         ",   14,  5.0,  False),
    ("r14_10",       "14d reserve change > 10%        ",   14, 10.0,  False),
    ("r14_15",       "14d reserve change > 15%        ",   14, 15.0,  False),
    ("r3_3",         "3d  reserve change > 3%         ",    3,  3.0,  False),
    ("r3_5",         "3d  reserve change > 5%         ",    3,  5.0,  False),
    ("accel",        "Accelerating (7d > 14d change)  ", None, None,  True ),
]


# ── Reserve change computation ────────────────────────────────────────────────

def _reserve_pct_change(
    res_series: pd.Series,
    date: pd.Timestamp,
    window_days: int,
) -> float | None:
    """
    Percentage change in TAO reserve from (date - window_days) to date.
    Uses the closest available observation on or before the target past date.
    Returns None if data is insufficient.
    """
    if date not in res_series.index:
        # Find closest date at or before
        past = res_series.loc[:date]
        if past.empty:
            return None
        res_now = float(past.iloc[-1])
    else:
        res_now = float(res_series.loc[date])

    if math.isnan(res_now) or res_now <= 0:
        return None

    past_date = date - pd.Timedelta(days=window_days)
    past_data = res_series.dropna().loc[:past_date]
    if past_data.empty:
        return None

    res_past = float(past_data.iloc[-1])
    if math.isnan(res_past) or res_past <= 0:
        return None

    return (res_now - res_past) / res_past * 100


def _passes_filter(
    reserves: pd.DataFrame,
    date: pd.Timestamp,
    netuid: int,
    window_days: int | None,
    min_pct: float | None,
    accelerating: bool,
) -> bool:
    """
    Returns True if this (date, netuid) entry passes the reserve filter.
    """
    if window_days is None and not accelerating:
        return True  # no filter

    if netuid not in reserves.columns:
        return False  # can't verify — skip

    res_series = reserves[netuid].dropna()
    if res_series.empty:
        return False

    if accelerating:
        chg7  = _reserve_pct_change(res_series, date, 7)
        chg14 = _reserve_pct_change(res_series, date, 14)
        if chg7 is None or chg14 is None:
            return False
        return chg7 > chg14  # 7d change > 14d change = speeding up

    chg = _reserve_pct_change(res_series, date, window_days)
    if chg is None:
        return False
    return chg >= min_pct


# ── Trail-25 simulation ───────────────────────────────────────────────────────

def _simulate_trail25(
    price_series: pd.Series,
    reserve_series: pd.Series,
) -> dict:
    """Trail-25 from entry day. Returns exit info."""
    if len(price_series) == 0:
        return {"exit_reason": "NO_DATA", "pnl_pct": 0.0, "days_held": 0}

    entry_price = float(price_series.iloc[0])
    if entry_price <= 0 or math.isnan(entry_price):
        return {"exit_reason": "NO_DATA", "pnl_pct": 0.0, "days_held": 0}

    trail_high  = entry_price
    trail_stop  = entry_price * (1 - TRAIL_STOP)

    for i in range(len(price_series)):
        date  = price_series.index[i]
        price = float(price_series.iloc[i])
        if price <= 0 or math.isnan(price):
            continue

        res = float(reserve_series.iloc[i]) if i < len(reserve_series) else 0.0
        if math.isnan(res):
            res = 0.0
        if res > POOL_EXIT_MAX:
            return {"exit_date": str(date.date()), "exit_price": price,
                    "exit_reason": "POOL_EXIT",
                    "pnl_pct": (price / entry_price - 1) * 100,
                    "days_held": i}

        if price > trail_high:
            trail_high = price
            trail_stop = price * (1 - TRAIL_STOP)

        if price <= trail_stop:
            return {"exit_date": str(date.date()), "exit_price": price,
                    "exit_reason": "TRAIL_STOP",
                    "pnl_pct": (price / entry_price - 1) * 100,
                    "days_held": i}

    last_price = float(price_series.iloc[-1])
    return {"exit_date": str(price_series.index[-1].date()),
            "exit_price": last_price,
            "exit_reason": "STILL_OPEN",
            "pnl_pct": (last_price / entry_price - 1) * 100,
            "days_held": len(price_series) - 1}


# ── Statistics ────────────────────────────────────────────────────────────────

def _stats(pnl_list: list[float]) -> dict:
    if not pnl_list:
        return {"n": 0, "win_rate": 0.0, "total": 0.0, "avg_win": 0.0,
                "avg_loss": 0.0, "sharpe": None, "median": 0.0}
    n      = len(pnl_list)
    wins   = [p for p in pnl_list if p > 0]
    losses = [p for p in pnl_list if p <= 0]
    mean   = sum(pnl_list) / n
    std    = math.sqrt(sum((p - mean) ** 2 for p in pnl_list) / max(n - 1, 1))
    sharpe = mean / std if std > 0 else None
    sorted_p = sorted(pnl_list)
    mid = n // 2
    median = (sorted_p[mid] + sorted_p[~mid]) / 2
    return {
        "n":        n,
        "win_rate": len(wins) / n * 100,
        "total":    sum(pnl_list),
        "avg_win":  sum(wins)   / len(wins)   if wins   else 0.0,
        "avg_loss": sum(losses) / len(losses) if losses else 0.0,
        "sharpe":   sharpe,
        "median":   median,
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

    log.info("Loading prices, reserves, scores…")
    prices   = load_prices(eng)
    reserves = load_reserves(eng, prices.index)
    scores   = load_scores(eng)
    log.info("Prices: %d days × %d subnets", len(prices), len(prices.columns))

    log.info("Building entry signals…")
    entries_A, entries_N2 = build_buckets(scores, prices, reserves)
    entries_c1 = build_strategy_c1(prices, reserves)

    def extract(df: pd.DataFrame, strat: str) -> list[dict]:
        out = []
        for (date, netuid), val in df.stack().items():
            if val:
                out.append({"date": date, "netuid": int(netuid), "strategy": strat})
        return out

    signals = extract(entries_A, "A") + extract(entries_N2, "N2") + extract(entries_c1, "C1")
    log.info("Total signals: %d  (A=%d  N2=%d  C1=%d)",
             len(signals),
             sum(1 for s in signals if s["strategy"] == "A"),
             sum(1 for s in signals if s["strategy"] == "N2"),
             sum(1 for s in signals if s["strategy"] == "C1"))

    # Pre-simulate all signals (Trail-25) — one simulation per signal, reused across filters
    log.info("Pre-simulating all %d signals with Trail-25 exit…", len(signals))

    trade_results: list[dict] = []

    for sig in signals:
        date   = sig["date"]
        netuid = sig["netuid"]

        if netuid not in prices.columns:
            continue

        price_series = prices[netuid].loc[date:].ffill().dropna()
        if len(price_series) < 2:
            continue

        res_series = (
            reserves[netuid].reindex(price_series.index, method="ffill").fillna(0)
            if netuid in reserves.columns
            else pd.Series(0.0, index=price_series.index)
        )

        # Compute reserve changes for all filter windows
        res_col = reserves[netuid].dropna() if netuid in reserves.columns else pd.Series(dtype=float)
        chg3  = _reserve_pct_change(res_col, date,  3) if len(res_col) > 0 else None
        chg7  = _reserve_pct_change(res_col, date,  7) if len(res_col) > 0 else None
        chg14 = _reserve_pct_change(res_col, date, 14) if len(res_col) > 0 else None

        result = _simulate_trail25(price_series, res_series)

        trade_results.append({
            "date":        str(date.date()) if hasattr(date, "date") else str(date),
            "netuid":      netuid,
            "strategy":    sig["strategy"],
            "entry_price": round(float(price_series.iloc[0]), 6),
            "pnl_pct":     round(result["pnl_pct"], 2),
            "exit_reason": result["exit_reason"],
            "days_held":   result["days_held"],
            "chg3":        round(chg3,  2) if chg3  is not None else None,
            "chg7":        round(chg7,  2) if chg7  is not None else None,
            "chg14":       round(chg14, 2) if chg14 is not None else None,
        })

    log.info("Simulated %d trades. Running filter variants…", len(trade_results))

    # ── Apply each filter and compute stats ────────────────────────────────────

    def apply_filter(rows: list[dict], fkey: str, window: int | None,
                     min_pct: float | None, accel: bool) -> list[dict]:
        if window is None and not accel:
            return rows  # no filter
        out = []
        for r in rows:
            if accel:
                c7, c14 = r["chg7"], r["chg14"]
                if c7 is None or c14 is None:
                    continue
                if c7 > c14:
                    out.append(r)
            else:
                chg = r[f"chg{window}"]
                if chg is None:
                    continue
                if chg >= min_pct:
                    out.append(r)
        return out

    # ── Print tables: overall + per strategy ──────────────────────────────────

    strategies = ["ALL", "A", "N2", "C1"]

    for strat in strategies:
        if strat == "ALL":
            base_rows = trade_results
            title = "ALL STRATEGIES COMBINED"
        else:
            base_rows = [r for r in trade_results if r["strategy"] == strat]
            title = f"STRATEGY {strat}"

        if not base_rows:
            continue

        print(f"\n{'═' * 110}")
        print(f"  {title}  ({len(base_rows)} total signals before filtering)")
        print(f"{'═' * 110}")
        print(f"  {'Filter':<40} {'Kept':>5} {'Filtered':>8} {'WinRate':>8} {'TotalPnL%':>11} "
              f"{'AvgWin%':>8} {'AvgLoss%':>9} {'Median%':>8} {'Sharpe':>8}")
        print("─" * 110)

        baseline_stats = None

        for fkey, label, window, min_pct, accel in FILTERS:
            filtered = apply_filter(base_rows, fkey, window, min_pct, accel)
            removed  = len(base_rows) - len(filtered)
            pnls     = [r["pnl_pct"] for r in filtered]
            s        = _stats(pnls)

            if fkey == "no_filter":
                baseline_stats = s
                delta_s = ""
            else:
                if baseline_stats and baseline_stats["total"] != 0:
                    delta = s["total"] - baseline_stats["total"]
                    delta_s = f"  Δ{delta:+.0f}"
                else:
                    delta_s = ""

            sharpe_s = f"{s['sharpe']:.3f}" if s["sharpe"] is not None else "   n/a"

            print(
                f"  {label:<40} {s['n']:>5} {removed:>8} {s['win_rate']:>7.1f}%"
                f" {s['total']:>+11.0f} {s['avg_win']:>+8.1f} {s['avg_loss']:>+9.1f}"
                f" {s['median']:>+8.1f} {sharpe_s:>8}{delta_s}"
            )

        print("─" * 110)

        # Highlight best filter for this strategy
        best = max(
            [(fkey, label, w, mp, ac)
             for fkey, label, w, mp, ac in FILTERS if fkey != "no_filter"],
            key=lambda t: _stats(
                [r["pnl_pct"] for r in apply_filter(base_rows, t[0], t[2], t[3], t[4])]
            )["total"] if apply_filter(base_rows, t[0], t[2], t[3], t[4]) else 0,
        )
        best_rows  = apply_filter(base_rows, best[0], best[2], best[3], best[4])
        best_stats = _stats([r["pnl_pct"] for r in best_rows])
        base_total = _stats([r["pnl_pct"] for r in base_rows])["total"]
        print(f"\n  Best filter for {strat}: {best[1].strip()}")
        print(f"  Keeps {len(best_rows)}/{len(base_rows)} signals ({len(base_rows) - len(best_rows)} filtered out)")
        print(f"  Total PnL: baseline {base_total:+.0f}%  →  filtered {best_stats['total']:+.0f}%  "
              f"(Δ{best_stats['total'] - base_total:+.0f}%)")
        print(f"  Win rate:  {_stats([r['pnl_pct'] for r in base_rows])['win_rate']:.1f}%  "
              f"→  {best_stats['win_rate']:.1f}%")

    # ── Show what fakeout trades look like in reserve terms ───────────────────
    print(f"\n{'═' * 110}")
    print("  RESERVE CHANGE DISTRIBUTION: winners vs losers (all signals)")
    print(f"{'═' * 110}")

    winners = [r for r in trade_results if r["pnl_pct"] > 0  and r["chg7"] is not None]
    losers  = [r for r in trade_results if r["pnl_pct"] <= 0 and r["chg7"] is not None]

    def _pct_above(rows, threshold):
        return sum(1 for r in rows if r["chg7"] >= threshold) / len(rows) * 100 if rows else 0

    print(f"\n  7-day reserve change at entry:")
    print(f"  {'Threshold':<20} {'Winners (n={:>4})':>16} {'Losers  (n={:>4})':>16}".format(len(winners), len(losers)))
    for thr in [0, 3, 5, 8, 10, 15]:
        wp = _pct_above(winners, thr)
        lp = _pct_above(losers,  thr)
        print(f"  chg7 >= {thr:>3}%         {wp:>14.1f}%  {lp:>14.1f}%")

    w_mean_chg7 = sum(r["chg7"] for r in winners) / len(winners) if winners else 0
    l_mean_chg7 = sum(r["chg7"] for r in losers)  / len(losers)  if losers  else 0
    print(f"\n  Mean 7d reserve change:  winners {w_mean_chg7:+.1f}%  |  losers {l_mean_chg7:+.1f}%")

    w_chg7_vals = sorted(r["chg7"] for r in winners)
    l_chg7_vals = sorted(r["chg7"] for r in losers)
    w_med = (w_chg7_vals[len(w_chg7_vals)//2]) if w_chg7_vals else 0
    l_med = (l_chg7_vals[len(l_chg7_vals)//2]) if l_chg7_vals else 0
    print(f"  Median 7d reserve change: winners {w_med:+.1f}%  |  losers {l_med:+.1f}%")

    # Per-strategy breakdown of reserve change signal
    print(f"\n  Per-strategy — mean 7d reserve change at entry:")
    for strat in ["A", "N2", "C1"]:
        sw = [r for r in winners if r["strategy"] == strat and r["chg7"] is not None]
        sl = [r for r in losers  if r["strategy"] == strat and r["chg7"] is not None]
        mw = sum(r["chg7"] for r in sw) / len(sw) if sw else 0
        ml = sum(r["chg7"] for r in sl) / len(sl) if sl else 0
        print(f"  {strat}: winners {mw:+.1f}% (n={len(sw)})  |  losers {ml:+.1f}% (n={len(sl)})")

    # ── Save full trade-level CSV ──────────────────────────────────────────────
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    out_path = OUTPUT_DIR / "reserve_filter_backtest.csv"
    pd.DataFrame(trade_results).to_csv(out_path, index=False)
    log.info("Trade-level data saved to %s", out_path)


# ── CLI ───────────────────────────────────────────────────────────────────────

def main() -> None:
    parser = argparse.ArgumentParser(description="Test TAO reserve growth as an entry filter")
    parser.add_argument("--db-host", default="localhost")
    parser.add_argument("--db-port", type=int, default=5432)
    parser.add_argument("--db-user", default="tao")
    parser.add_argument("--db-name", default="tao_fund")
    args = parser.parse_args()

    run(
        db_host=args.db_host,
        db_port=args.db_port,
        db_user=args.db_user,
        db_pass=os.environ.get("POSTGRES_PASSWORD", ""),
        db_name=args.db_name,
    )


if __name__ == "__main__":
    main()
