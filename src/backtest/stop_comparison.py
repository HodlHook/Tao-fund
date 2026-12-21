"""
Stop Strategy Comparison — Tight Initial Stop vs Trail-25 from Entry

Tests whether adding a tight "prove-it" stop before the trailing stop
improves overall performance vs the current Trail-25-from-entry baseline.

Each entry signal is simulated under ALL variants simultaneously so the
comparison is apples-to-apples (same trades, different exit logic only).

Variants:
  baseline    Trail-25 from entry (current system)
  tight5_10   -5%  initial stop, activate Trail-25 when up +10%
  tight7_12   -7%  initial stop, activate Trail-25 when up +12%
  tight7_15   -7%  initial stop, activate Trail-25 when up +15%
  tight10_15  -10% initial stop, activate Trail-25 when up +15%
  tight10_20  -10% initial stop, activate Trail-25 when up +20%

Usage:
  python -m src.backtest.stop_comparison
  python -m src.backtest.stop_comparison --db-host localhost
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

# (key, display_label, initial_stop_pct, activation_pct)
# initial_stop_pct=None → Trail-25 active immediately (baseline)
VARIANTS: list[tuple[str, str, float | None, float | None]] = [
    ("baseline",   "Baseline   Trail-25 from entry   ",  None,  None ),
    ("tight5_10",  "Tight-5%  → activate at +10%     ",  0.05,  0.10 ),
    ("tight7_12",  "Tight-7%  → activate at +12%     ",  0.07,  0.12 ),
    ("tight7_15",  "Tight-7%  → activate at +15%     ",  0.07,  0.15 ),
    ("tight10_15", "Tight-10% → activate at +15%     ",  0.10,  0.15 ),
    ("tight10_20", "Tight-10% → activate at +20%     ",  0.10,  0.20 ),
]


# ── Core simulation ───────────────────────────────────────────────────────────

def simulate_trade(
    price_series: pd.Series,
    reserve_series: pd.Series,
    initial_stop_pct: float | None,
    activation_pct: float | None,
    trail_pct: float = TRAIL_STOP,
) -> dict:
    """
    Simulate one trade under a given exit variant.

    price_series:   daily prices from entry date onward (index[0] = entry day)
    reserve_series: daily TAO reserves aligned to same index
    initial_stop_pct: hard stop below entry (None = disabled, baseline)
    activation_pct:   price must reach this gain above entry before Trail-25 activates

    Returns dict: exit_date, exit_price, exit_reason, pnl_pct, days_held
    """
    if len(price_series) == 0:
        return {"exit_reason": "NO_DATA", "pnl_pct": 0.0, "days_held": 0, "exit_date": "", "exit_price": 0.0}

    entry_price = float(price_series.iloc[0])
    if entry_price <= 0 or math.isnan(entry_price):
        return {"exit_reason": "NO_DATA", "pnl_pct": 0.0, "days_held": 0, "exit_date": "", "exit_price": 0.0}

    is_baseline     = initial_stop_pct is None
    activated       = is_baseline
    trail_high      = entry_price if is_baseline else None
    trail_stop_val  = entry_price * (1 - trail_pct) if is_baseline else None
    init_stop_val   = entry_price * (1 - initial_stop_pct) if not is_baseline else None
    act_target      = entry_price * (1 + activation_pct)   if not is_baseline else None

    for i in range(len(price_series)):
        date  = price_series.index[i]
        price = float(price_series.iloc[i])
        if price <= 0 or math.isnan(price):
            continue

        reserve = float(reserve_series.iloc[i]) if i < len(reserve_series) else 0.0
        if math.isnan(reserve):
            reserve = 0.0

        # Pool exit — alpha edge gone
        if reserve > POOL_EXIT_MAX:
            return {
                "exit_date": str(date.date()), "exit_price": price,
                "exit_reason": "POOL_EXIT",
                "pnl_pct": (price / entry_price - 1) * 100,
                "days_held": i,
            }

        if not activated:
            # Hard initial stop
            if price <= init_stop_val:
                return {
                    "exit_date": str(date.date()), "exit_price": price,
                    "exit_reason": "INITIAL_STOP",
                    "pnl_pct": (price / entry_price - 1) * 100,
                    "days_held": i,
                }
            # Activation: switch to Trail-25 from this price
            if price >= act_target:
                activated      = True
                trail_high     = price
                trail_stop_val = price * (1 - trail_pct)
                # Don't check trail stop on the day we activate (price > trail_stop_val guaranteed)
        else:
            # Trail-25 active — update high and check stop
            if price > trail_high:
                trail_high     = price
                trail_stop_val = price * (1 - trail_pct)
            if price <= trail_stop_val:
                return {
                    "exit_date": str(date.date()), "exit_price": price,
                    "exit_reason": "TRAIL_STOP",
                    "pnl_pct": (price / entry_price - 1) * 100,
                    "days_held": i,
                }

    # Never exited — still open at last data point
    last_price = float(price_series.iloc[-1])
    return {
        "exit_date": str(price_series.index[-1].date()),
        "exit_price": last_price,
        "exit_reason": "STILL_OPEN",
        "pnl_pct": (last_price / entry_price - 1) * 100,
        "days_held": len(price_series) - 1,
    }


# ── Signal extraction ─────────────────────────────────────────────────────────

def _extract_signals(entries_df: pd.DataFrame, strategy: str) -> list[dict]:
    signals = []
    stacked = entries_df.stack()
    for (date, netuid), val in stacked.items():
        if val:
            signals.append({"date": date, "netuid": int(netuid), "strategy": strategy})
    return signals


# ── Statistics helpers ────────────────────────────────────────────────────────

def _stats(pnl_list: list[float]) -> dict:
    if not pnl_list:
        return {"n": 0, "win_rate": 0, "total": 0, "avg_win": 0, "avg_loss": 0, "sharpe": None}
    n       = len(pnl_list)
    wins    = [p for p in pnl_list if p > 0]
    losses  = [p for p in pnl_list if p <= 0]
    mean    = sum(pnl_list) / n
    std     = math.sqrt(sum((p - mean) ** 2 for p in pnl_list) / max(n - 1, 1))
    sharpe  = mean / std if std > 0 else None
    return {
        "n":        n,
        "win_rate": len(wins) / n * 100,
        "total":    sum(pnl_list),
        "avg_win":  sum(wins) / len(wins) if wins else 0,
        "avg_loss": sum(losses) / len(losses) if losses else 0,
        "sharpe":   sharpe,
    }


# ── Main comparison ───────────────────────────────────────────────────────────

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

    signals = (
        _extract_signals(entries_A,  "A")  +
        _extract_signals(entries_N2, "N2") +
        _extract_signals(entries_c1, "C1")
    )
    n_a  = sum(1 for s in signals if s["strategy"] == "A")
    n_n2 = sum(1 for s in signals if s["strategy"] == "N2")
    n_c1 = sum(1 for s in signals if s["strategy"] == "C1")
    log.info("Total signals: %d  (A=%d  N2=%d  C1=%d)", len(signals), n_a, n_n2, n_c1)

    log.info("Simulating all signals under %d exit variants…", len(VARIANTS))

    all_rows: list[dict] = []

    for sig in signals:
        date   = sig["date"]
        netuid = sig["netuid"]

        if netuid not in prices.columns:
            continue

        price_series = prices[netuid].loc[date:].ffill().dropna()
        if len(price_series) < 2:
            continue

        if netuid in reserves.columns:
            res_series = reserves[netuid].reindex(price_series.index, method="ffill").fillna(0)
        else:
            res_series = pd.Series(0.0, index=price_series.index)

        entry_price = float(price_series.iloc[0])
        row = {
            "date":        str(date.date()) if hasattr(date, "date") else str(date),
            "netuid":      netuid,
            "strategy":    sig["strategy"],
            "entry_price": round(entry_price, 6),
        }

        for key, _label, init_stop, act_pct in VARIANTS:
            r = simulate_trade(price_series, res_series, init_stop, act_pct)
            row[f"{key}_pnl"]    = round(r["pnl_pct"], 2)
            row[f"{key}_reason"] = r["exit_reason"]
            row[f"{key}_days"]   = r["days_held"]

        all_rows.append(row)

    if not all_rows:
        log.warning("No trades to compare.")
        return

    log.info("Simulated %d trades. Computing statistics…", len(all_rows))

    # ── Print comparison table ─────────────────────────────────────────────────
    baseline_pnls = [r["baseline_pnl"] for r in all_rows]

    print("\n" + "═" * 100)
    print(f"{'STOP STRATEGY COMPARISON':^100}")
    print(f"{'Signals: A=' + str(n_a) + '  N2=' + str(n_n2) + '  C1=' + str(n_c1) + '  Total=' + str(len(all_rows)):^100}")
    print("═" * 100)
    print(f"  {'Variant':<40} {'Trades':>6} {'WinRate':>8} {'TotalPnL%':>10} {'AvgWin%':>8} {'AvgLoss%':>9} {'Sharpe':>8} {'Saved':>6} {'Hurt':>5} {'Net∆%':>8}")
    print("─" * 100)

    for key, label, _init, _act in VARIANTS:
        pnls = [r[f"{key}_pnl"] for r in all_rows]
        s    = _stats(pnls)

        if key == "baseline":
            saved_n = saved_val = hurt_n = hurt_val = 0
            net_delta = 0.0
        else:
            # Saved: baseline was worse (more negative or smaller positive) → this variant better
            saved_trades  = [r for r in all_rows if r[f"{key}_pnl"] > r["baseline_pnl"]]
            hurt_trades   = [r for r in all_rows if r[f"{key}_pnl"] < r["baseline_pnl"]]
            saved_n   = len(saved_trades)
            hurt_n    = len(hurt_trades)
            saved_val = sum(r[f"{key}_pnl"] - r["baseline_pnl"] for r in saved_trades)
            hurt_val  = sum(r[f"{key}_pnl"] - r["baseline_pnl"] for r in hurt_trades)
            net_delta = saved_val + hurt_val

        sharpe_s = f"{s['sharpe']:.3f}" if s["sharpe"] is not None else "  n/a"
        saved_s  = f"{saved_n:>5}  " if key != "baseline" else "     - "
        hurt_s   = f"{hurt_n:>4}  " if key != "baseline" else "    - "
        net_s    = f"{net_delta:>+8.1f}" if key != "baseline" else "       -"

        print(
            f"  {label:<40} {s['n']:>6} {s['win_rate']:>7.1f}%"
            f" {s['total']:>+10.1f} {s['avg_win']:>+8.1f} {s['avg_loss']:>+9.1f}"
            f" {sharpe_s:>8} {saved_s}{hurt_s}{net_s}"
        )

    print("═" * 100)

    # ── Per-strategy breakdown ─────────────────────────────────────────────────
    for strat in ["A", "N2", "C1"]:
        sub = [r for r in all_rows if r["strategy"] == strat]
        if not sub:
            continue
        print(f"\n── Strategy {strat} ({len(sub)} trades) " + "─" * 60)
        print(f"  {'Variant':<40} {'WinRate':>8} {'TotalPnL%':>10} {'AvgWin%':>8} {'AvgLoss%':>9} {'Sharpe':>8}")
        for key, label, _i, _a in VARIANTS:
            pnls = [r[f"{key}_pnl"] for r in sub]
            s    = _stats(pnls)
            sharpe_s = f"{s['sharpe']:.3f}" if s["sharpe"] is not None else "  n/a"
            print(f"  {label:<40} {s['win_rate']:>7.1f}% {s['total']:>+10.1f} {s['avg_win']:>+8.1f} {s['avg_loss']:>+9.1f} {sharpe_s:>8}")

    # ── Exit reason breakdown per variant ─────────────────────────────────────
    print("\n── Exit reason breakdown ─────────────────────────────────────────────────────")
    for key, label, _i, _a in VARIANTS:
        reasons: dict[str, list[float]] = {}
        for r in all_rows:
            reason = r[f"{key}_reason"]
            reasons.setdefault(reason, []).append(r[f"{key}_pnl"])
        parts = "  ".join(
            f"{reason}:{len(pnls)}(avg{sum(pnls)/len(pnls):+.0f}%)"
            for reason, pnls in sorted(reasons.items())
        )
        print(f"  {label:<40} {parts}")

    # ── Trades changed most (top 15 saved / hurt by best non-baseline variant) ─
    best_variant_key = max(
        [key for key, *_ in VARIANTS if key != "baseline"],
        key=lambda k: _stats([r[f"{k}_pnl"] for r in all_rows])["total"],
    )
    best_label = next(label for key, label, *_ in VARIANTS if key == best_variant_key)

    print(f"\n── Trades most improved by {best_label.strip()} ──────────────────────────────")
    print(f"  {'Date':<12} {'Netuid':>6} {'Strat':>5}  {'Baseline%':>10}  {'New%':>8}  {'Delta%':>8}  {'Old exit':<15}  {'New exit'}")
    improved = sorted(
        [r for r in all_rows if r[f"{best_variant_key}_pnl"] > r["baseline_pnl"]],
        key=lambda r: r[f"{best_variant_key}_pnl"] - r["baseline_pnl"],
        reverse=True,
    )[:15]
    for r in improved:
        delta = r[f"{best_variant_key}_pnl"] - r["baseline_pnl"]
        print(f"  {r['date']:<12} {r['netuid']:>6} {r['strategy']:>5}  "
              f"{r['baseline_pnl']:>+10.1f}  {r[f'{best_variant_key}_pnl']:>+8.1f}  "
              f"{delta:>+8.1f}  {r['baseline_reason']:<15}  {r[f'{best_variant_key}_reason']}")

    print(f"\n── Trades made worse by {best_label.strip()} ───────────────────────────────────")
    print(f"  {'Date':<12} {'Netuid':>6} {'Strat':>5}  {'Baseline%':>10}  {'New%':>8}  {'Delta%':>8}  {'Old exit':<15}  {'New exit'}")
    worsened = sorted(
        [r for r in all_rows if r[f"{best_variant_key}_pnl"] < r["baseline_pnl"]],
        key=lambda r: r[f"{best_variant_key}_pnl"] - r["baseline_pnl"],
    )[:15]
    for r in worsened:
        delta = r[f"{best_variant_key}_pnl"] - r["baseline_pnl"]
        print(f"  {r['date']:<12} {r['netuid']:>6} {r['strategy']:>5}  "
              f"{r['baseline_pnl']:>+10.1f}  {r[f'{best_variant_key}_pnl']:>+8.1f}  "
              f"{delta:>+8.1f}  {r['baseline_reason']:<15}  {r[f'{best_variant_key}_reason']}")

    print("\n" + "═" * 100)

    # ── Save CSV ───────────────────────────────────────────────────────────────
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    out_path = OUTPUT_DIR / "stop_comparison.csv"
    pd.DataFrame(all_rows).to_csv(out_path, index=False)
    log.info("Full trade-level results saved to %s", out_path)


# ── CLI ───────────────────────────────────────────────────────────────────────

def main() -> None:
    parser = argparse.ArgumentParser(description="Compare stop strategies on all entry signals")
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
