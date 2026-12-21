"""
A-Sizing Test — isolated score-based position sizing for Strategy A

Hypothesis: parabolic score ≥ 62 predicts better A outcomes (+0.133 correlation).
Sizing UP on high-score A entries should improve Sharpe without hurting total PnL.

Key design: test upsize-only variants (don't penalise low-score) AND
symmetric variants (upsize high, downsize low) to see which is better.

Also tests combining with V4 exit (score-decay tighten to 15%).

Variants:
  F0   Flat 1.0 TAO (baseline)
  U1   Score ≥ 62 → 1.5×, else 1.0×          (upsize only)
  U2   Score ≥ 62 → 2.0×, else 1.0×          (aggressive upsize only)
  S1   Score ≥ 62 → 1.5×, else 0.75×         (symmetric)
  S2   Score ≥ 62 → 1.5×, else 0.5×          (hard symmetric)
  G1   Score ≥ 65 → 2.0×, ≥ 62 → 1.5×, else 1.0×  (graduated)
  V4   Flat 1.0 + V4 exit only               (exit improvement alone)
  U1V4 U1 + V4 exit                          (best sizing + best exit)
  G1V4 G1 + V4 exit

Usage:
  python -m src.backtest.a_sizing_test
  python -m src.backtest.a_sizing_test --db-host localhost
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

log = logging.getLogger(__name__)
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
    stream=sys.stdout,
)

POOL_EXIT_MAX = 150_000.0
OUTPUT_DIR    = Path("data/backtest")


# ── Score lookup ───────────────────────────────────────────────────────────────

def _build_score_lookup(scores: pd.DataFrame) -> dict[tuple, float]:
    lk: dict[tuple, float] = {}
    for _, row in scores.iterrows():
        lk[(row["checkpoint_date"], int(row["netuid"]))] = float(row["parabolic_score"] or 0)
    return lk


def _score_at(lookup: dict, date: pd.Timestamp, netuid: int) -> float:
    for delta in range(14):
        d = date - pd.Timedelta(days=delta)
        if (d, netuid) in lookup:
            return lookup[(d, netuid)]
    return 55.0


def _score_during_trade(lookup: dict, date: pd.Timestamp, netuid: int) -> float | None:
    """Score at or just before a given date during an open trade."""
    for delta in range(14):
        d = date - pd.Timedelta(days=delta)
        if (d, netuid) in lookup:
            return lookup[(d, netuid)]
    return None


# ── Exit helpers ───────────────────────────────────────────────────────────────

def _sim(
    price_s: pd.Series,
    res_s: pd.Series,
    position: float,
    score_lookup: dict,
    netuid: int,
    use_v4: bool,
    base_trail: float = 0.25,
) -> dict:
    """Trail-25 (optionally with V4 score-decay tighten to 15%)."""
    ep = float(price_s.iloc[0])
    if ep <= 0 or math.isnan(ep):
        return {"pnl_pct": 0.0, "pnl_tao": 0.0, "days_held": 0, "exit_reason": "NO_DATA"}

    trail_high = ep
    trail_pct  = base_trail

    for i in range(len(price_s)):
        price = float(price_s.iloc[i])
        if price <= 0 or math.isnan(price):
            continue
        res = float(res_s.iloc[i]) if i < len(res_s) else 0.0
        if res > POOL_EXIT_MAX:
            pct = (price / ep - 1) * 100
            return {"pnl_pct": pct, "pnl_tao": pct / 100 * position,
                    "days_held": i, "exit_reason": "POOL_EXIT"}

        # V4: check score decay at weekly intervals
        if use_v4 and i > 0 and i % 7 == 0:
            score = _score_during_trade(score_lookup, price_s.index[i], netuid)
            if score is not None and score < 45:
                trail_pct = 0.15

        if price > trail_high:
            trail_high = price
        if price <= trail_high * (1 - trail_pct):
            pct = (price / ep - 1) * 100
            return {"pnl_pct": pct, "pnl_tao": pct / 100 * position,
                    "days_held": i, "exit_reason": "TRAIL_STOP"}

    last = float(price_s.iloc[-1])
    pct = (last / ep - 1) * 100
    return {"pnl_pct": pct, "pnl_tao": pct / 100 * position,
            "days_held": len(price_s) - 1, "exit_reason": "STILL_OPEN"}


# ── Sizing functions ───────────────────────────────────────────────────────────

def _size(key: str, score: float) -> float:
    if   key == "F0":  return 1.0
    elif key == "U1":  return 1.5 if score >= 62 else 1.0
    elif key == "U2":  return 2.0 if score >= 62 else 1.0
    elif key == "S1":  return 1.5 if score >= 62 else 0.75
    elif key == "S2":  return 1.5 if score >= 62 else 0.5
    elif key == "G1":  return (2.0 if score >= 65 else 1.5 if score >= 62 else 1.0)
    elif key == "V4":  return 1.0
    elif key == "U1V4":return 1.5 if score >= 62 else 1.0
    elif key == "G1V4":return (2.0 if score >= 65 else 1.5 if score >= 62 else 1.0)
    return 1.0

def _uses_v4(key: str) -> bool:
    return key in ("V4", "U1V4", "G1V4")


VARIANTS = [
    ("F0",   "Flat 1.0 TAO (baseline)               "),
    ("U1",   "Score≥62 → 1.5×, else 1.0×            "),
    ("U2",   "Score≥62 → 2.0×, else 1.0×            "),
    ("S1",   "Score≥62 → 1.5×, else 0.75×           "),
    ("S2",   "Score≥62 → 1.5×, else 0.5×            "),
    ("G1",   "Score≥65→2×, ≥62→1.5×, else 1.0×      "),
    ("V4",   "Flat 1.0 + V4 score-decay exit         "),
    ("U1V4", "Score≥62→1.5× + V4 exit               "),
    ("G1V4", "Score≥65→2×,≥62→1.5× + V4 exit        "),
]


# ── Statistics ────────────────────────────────────────────────────────────────

def _stats(pnl_tao: list[float]) -> dict:
    if not pnl_tao:
        return {"n": 0, "win_rate": 0.0, "total": 0.0,
                "avg_win": 0.0, "avg_loss": 0.0, "sharpe": None, "median": 0.0}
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
        "median":   sorted(pnl_tao)[n // 2],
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
    score_lk = _build_score_lookup(scores)
    log.info("Prices: %d days × %d subnets", len(prices), len(prices.columns))

    log.info("Building Strategy A entry signals…")
    entries_A, _ = build_buckets(scores, prices, reserves)

    signals = [
        {"date": d, "netuid": int(n)}
        for (d, n), v in entries_A.stack().items() if v
    ]
    log.info("Strategy A signals: %d", len(signals))

    log.info("Simulating…")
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
        score = _score_at(score_lk, date, netuid)
        row   = {
            "date":   str(date.date()) if hasattr(date, "date") else str(date),
            "netuid": netuid,
            "score":  round(score, 1),
        }
        for vkey, _ in VARIANTS:
            pos    = _size(vkey, score)
            result = _sim(price_s, res_s, pos, score_lk, netuid, _uses_v4(vkey))
            row[f"{vkey}_tao"]    = round(result["pnl_tao"], 4)
            row[f"{vkey}_pct"]    = round(result["pnl_pct"], 2)
            row[f"{vkey}_reason"] = result["exit_reason"]
            row[f"{vkey}_size"]   = pos
        rows.append(row)

    log.info("Simulated %d trades.", len(rows))

    # ── Score distribution breakdown ──────────────────────────────────────────
    print(f"\n{'═' * 70}")
    print("  STRATEGY A — SCORE DISTRIBUTION AT ENTRY")
    print(f"{'═' * 70}")
    buckets = [(55, 58), (58, 60), (60, 62), (62, 65), (65, 100)]
    print(f"  {'Score range':<15} {'n':>4} {'Wins':>5} {'WinRate':>8} "
          f"{'AvgPnL%':>9} {'MedianPnL%':>11}")
    print("  " + "─" * 55)
    for lo, hi in buckets:
        sub  = [r for r in rows if lo <= r["score"] < hi]
        if not sub:
            continue
        pnls = [r["F0_pct"] for r in sub]
        wins = sum(1 for p in pnls if p > 0)
        med  = sorted(pnls)[len(pnls) // 2]
        print(f"  {lo}–{hi:<11} {len(sub):>4} {wins:>5} "
              f"{wins/len(sub)*100:>7.1f}% {sum(pnls)/len(pnls):>+9.1f}% {med:>+11.1f}%")

    # ── Variant comparison ─────────────────────────────────────────────────────
    print(f"\n{'═' * 100}")
    print("  SIZING VARIANTS — Strategy A")
    print(f"{'═' * 100}")
    print(f"  {'Variant':<42} {'Trades':>6} {'WinRate':>8} {'Total TAO':>10} "
          f"{'AvgWin':>8} {'AvgLoss':>9} {'Sharpe':>8} {'Median':>8} {'ΔSharpe':>9}")
    print("  " + "─" * 98)

    baseline_sharpe = None
    for vkey, label in VARIANTS:
        tao_pnls = [r[f"{vkey}_tao"] for r in rows]
        s        = _stats(tao_pnls)
        sh_s     = f"{s['sharpe']:.3f}" if s["sharpe"] else "  n/a"

        if baseline_sharpe is None:
            baseline_sharpe = s["sharpe"] or 0.0
            delta_s = "    —"
            flag    = ""
        else:
            delta = (s["sharpe"] or 0) - baseline_sharpe
            delta_s = f"{delta:>+.3f}"
            flag = " ◀" if (s["sharpe"] or 0) > baseline_sharpe else ""

        # Avg position size for this variant
        avg_size = sum(r[f"{vkey}_size"] for r in rows) / len(rows)

        print(
            f"  {label:<42} {s['n']:>6} {s['win_rate']:>7.1f}%"
            f" {s['total']:>+10.3f} {s['avg_win']:>+8.3f} {s['avg_loss']:>+9.3f}"
            f" {sh_s:>8} {s['median']:>+8.3f} {delta_s:>9}{flag}"
            f"  (avg size {avg_size:.2f}×)"
        )

    # ── Head-to-head: best sizing vs baseline, trade by trade ─────────────────
    print(f"\n{'─' * 60}")
    print("  Trade-by-trade: how sizing changes individual outcomes")

    # Find best sizing variant
    best_key = max(
        [vkey for vkey, _ in VARIANTS if vkey != "F0"],
        key=lambda k: (_stats([r[f"{k}_tao"] for r in rows])["sharpe"] or 0),
    )
    best_label = next(l for k, l in VARIANTS if k == best_key)
    print(f"  Comparing F0 (flat) vs {best_key} ({best_label.strip()})")

    # Trades where sizing changes the outcome category (W→L or L→W)
    changed = []
    for r in rows:
        was_win  = r["F0_pct"] > 0
        now_win  = r[f"{best_key}_pct"] > 0
        if was_win != now_win:
            changed.append(r)

    print(f"  Trades that flip W↔L due to sizing: {len(changed)} "
          f"(should be 0 — sizing never changes direction, only magnitude)")

    # Where sizing amplifies or dampens returns
    amplified = [(r, r[f"{best_key}_tao"] - r["F0_tao"]) for r in rows]
    amplified.sort(key=lambda x: -abs(x[1]))
    print(f"\n  Top 10 trades most affected by {best_key} sizing:")
    print(f"  {'Date':<12} {'Netuid':>6} {'Score':>6}  {'F0 TAO':>8}  "
          f"{'New TAO':>8}  {'Delta':>8}  {'Size':>6}")
    for r, delta in amplified[:10]:
        print(f"  {r['date']:<12} {r['netuid']:>6} {r['score']:>6.1f}"
              f"  {r['F0_tao']:>+8.3f}  {r[f'{best_key}_tao']:>+8.3f}"
              f"  {delta:>+8.3f}  {r[f'{best_key}_size']:>6.1f}×")

    # ── Save ──────────────────────────────────────────────────────────────────
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    out_path = OUTPUT_DIR / "a_sizing_test.csv"
    pd.DataFrame(rows).to_csv(out_path, index=False)
    log.info("Saved to %s", out_path)


def main() -> None:
    parser = argparse.ArgumentParser(description="Isolated A score-based sizing test")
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
