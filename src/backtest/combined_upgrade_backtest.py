"""
Combined Upgrade Backtest

Second-pass comparison of deployable mixed-strategy stacks:

  Baseline:
    A baseline      + Trail-25
    N2 baseline     + Trail-25
    C1 baseline     + Trail-25

  Candidate:
    A-v2 delayed 3d + Trail-25
    N2-v2 slope>0   + V4 score-decay exit
    C1-core 0-10%   + Trail-25

  Also compare:
    - Candidate but keep full C1 instead of C1-core
    - Candidate with C1-core + V1 wide-winner exit

This is not a VectorBT portfolio object. It is a signal-level mixed-strategy
comparison using the same signal builders and the validated custom exit logic.
That is the cleanest way to test V4 in combination with the new entry ideas.

Usage:
  NUMBA_DISABLE_JIT=1 python -m src.backtest.combined_upgrade_backtest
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

from src.backtest.hybrid_backtest import build_buckets, load_prices, load_reserves, load_scores
from src.backtest.strategy_c1_backtest import build_strategy_c1
from src.backtest.next_strategy_lab import _build_c1_split
from src.backtest.approved_strategy import build_approved_entries
from src.backtest.exit_timing_backtest import _build_score_lookup, _sim_v0, _sim_v1, _sim_v4

log = logging.getLogger(__name__)
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
    stream=sys.stdout,
)

OUTPUT_DIR = Path("data/backtest")
SIZE_A = 1.0
SIZE_N2 = 0.5
SIZE_C1 = 0.5


def _extract_signals(entries: pd.DataFrame, strategy: str, size_tao: float) -> list[dict]:
    return [
        {"date": d, "netuid": int(n), "strategy": strategy, "size_tao": size_tao}
        for (d, n), v in entries.stack().items() if v
    ]


def _simulate_signal_set(
    signals: list[dict],
    prices: pd.DataFrame,
    reserves: pd.DataFrame,
    score_lookup: dict,
    exit_map: dict[str, str],
) -> list[dict]:
    """
    exit_map:
      strategy -> one of {"V0", "V1", "V4"}
    """
    rows: list[dict] = []
    sim_fn_by_key = {
        "V0": _sim_v0,
        "V1": _sim_v1,
        "V4": _sim_v4,
    }

    for sig in signals:
        date = sig["date"]
        netuid = sig["netuid"]
        strategy = sig["strategy"]
        size_tao = sig["size_tao"]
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

        exit_key = exit_map[strategy]
        sim_fn = sim_fn_by_key[exit_key]
        kwargs = {"netuid": netuid, "score_lookup": score_lookup}
        result = sim_fn(price_s, res_s, **kwargs) if exit_key == "V4" else sim_fn(price_s, res_s)

        pnl_pct = float(result["pnl_pct"])
        pnl_tao = pnl_pct / 100 * size_tao
        rows.append({
            "date": str(date.date()) if hasattr(date, "date") else str(date),
            "netuid": netuid,
            "strategy": strategy,
            "size_tao": size_tao,
            "exit_variant": exit_key,
            "pnl_pct": pnl_pct,
            "pnl_tao": pnl_tao,
            "days_held": result.get("days_held", 0),
            "exit_reason": result.get("exit_reason", "?"),
        })
    return rows


def _stats(rows: list[dict]) -> dict:
    if not rows:
        return {
            "trades": 0, "win_rate": 0.0, "total_tao": 0.0, "avg_win_tao": 0.0,
            "avg_loss_tao": 0.0, "sharpe": None, "avg_days_w": 0.0, "avg_days_l": 0.0,
        }
    pnls = [r["pnl_tao"] for r in rows]
    wins = [r for r in rows if r["pnl_tao"] > 0]
    losses = [r for r in rows if r["pnl_tao"] <= 0]
    mean = sum(pnls) / len(pnls)
    std = math.sqrt(sum((p - mean) ** 2 for p in pnls) / max(len(pnls) - 1, 1))
    return {
        "trades": len(rows),
        "win_rate": len(wins) / len(rows) * 100,
        "total_tao": sum(pnls),
        "avg_win_tao": sum(r["pnl_tao"] for r in wins) / len(wins) if wins else 0.0,
        "avg_loss_tao": sum(r["pnl_tao"] for r in losses) / len(losses) if losses else 0.0,
        "sharpe": mean / std if std > 0 else None,
        "avg_days_w": sum(r["days_held"] for r in wins) / len(wins) if wins else 0.0,
        "avg_days_l": sum(r["days_held"] for r in losses) / len(losses) if losses else 0.0,
    }


def _describe(label: str, rows: list[dict]) -> dict:
    s = _stats(rows)
    s["label"] = label
    s["n_A"] = sum(1 for r in rows if r["strategy"] == "A")
    s["n_N2"] = sum(1 for r in rows if r["strategy"] == "N2")
    s["n_C1"] = sum(1 for r in rows if r["strategy"] == "C1")
    return s


def print_results(results: list[dict]) -> None:
    print("\n" + "═" * 126)
    print(f"{'COMBINED UPGRADE BACKTEST':^126}")
    print("═" * 126)
    print(f"{'Portfolio':<34} {'Trades':>6} {'A':>4} {'N2':>4} {'C1':>4} {'WR%':>7} {'Total TAO':>11} {'Sharpe':>8} {'AvgWin':>9} {'AvgLoss':>10}")
    print("─" * 126)
    for r in results:
        sharpe_s = f"{r['sharpe']:.3f}" if r.get("sharpe") is not None else "n/a"
        print(
            f"{r['label']:<34} {r['trades']:>6} {r['n_A']:>4} {r['n_N2']:>4} {r['n_C1']:>4}"
            f" {r['win_rate']:>6.1f}% {r['total_tao']:>+11.2f} {sharpe_s:>8}"
            f" {r['avg_win_tao']:>+8.3f} {r['avg_loss_tao']:>+9.3f}"
        )
    print("═" * 126)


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
    prices = load_prices(eng)
    reserves = load_reserves(eng, prices.index)
    scores = load_scores(eng)
    score_lookup = _build_score_lookup(scores)
    log.info("Prices: %d days × %d subnets", len(prices), len(prices.columns))

    log.info("Building baseline and upgraded entry sets…")
    entries_a, entries_n2 = build_buckets(scores, prices, reserves)
    entries_c1 = build_strategy_c1(prices, reserves)

    entries_a_v2, entries_n2_v2, _entries_c1_approved = build_approved_entries(scores, prices, reserves)
    entries_c1_core = _build_c1_split(prices, reserves, 0, 10)

    baseline_signals = (
        _extract_signals(entries_a, "A", SIZE_A) +
        _extract_signals(entries_n2, "N2", SIZE_N2) +
        _extract_signals(entries_c1, "C1", SIZE_C1)
    )
    candidate_signals = (
        _extract_signals(entries_a_v2, "A", SIZE_A) +
        _extract_signals(entries_n2_v2, "N2", SIZE_N2) +
        _extract_signals(entries_c1_core, "C1", SIZE_C1)
    )
    candidate_full_c1_signals = (
        _extract_signals(entries_a_v2, "A", SIZE_A) +
        _extract_signals(entries_n2_v2, "N2", SIZE_N2) +
        _extract_signals(entries_c1, "C1", SIZE_C1)
    )

    log.info(
        "Signal counts | baseline: A=%d N2=%d C1=%d | candidate: A=%d N2=%d C1-core=%d",
        int(entries_a.sum().sum()), int(entries_n2.sum().sum()), int(entries_c1.sum().sum()),
        int(entries_a_v2.sum().sum()), int(entries_n2_v2.sum().sum()), int(entries_c1_core.sum().sum()),
    )

    portfolios = [
        (
            "Baseline stack",
            baseline_signals,
            {"A": "V0", "N2": "V0", "C1": "V0"},
        ),
        (
            "Candidate stack",
            candidate_signals,
            {"A": "V0", "N2": "V4", "C1": "V0"},
        ),
        (
            "Candidate + full C1",
            candidate_full_c1_signals,
            {"A": "V0", "N2": "V4", "C1": "V0"},
        ),
        (
            "Candidate + C1-core V1",
            candidate_signals,
            {"A": "V0", "N2": "V4", "C1": "V1"},
        ),
    ]

    results = []
    trade_rows: list[dict] = []
    for label, signals, exit_map in portfolios:
        log.info("Simulating %s (%d signals)…", label, len(signals))
        rows = _simulate_signal_set(signals, prices, reserves, score_lookup, exit_map)
        results.append(_describe(label, rows))
        for r in rows:
            trade_rows.append({"portfolio": label, **r})

    print_results(results)

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(results).to_csv(OUTPUT_DIR / "combined_upgrade_summary.csv", index=False)
    pd.DataFrame(trade_rows).to_csv(OUTPUT_DIR / "combined_upgrade_trades.csv", index=False)
    log.info("Saved to %s and %s",
             OUTPUT_DIR / "combined_upgrade_summary.csv",
             OUTPUT_DIR / "combined_upgrade_trades.csv")


def main() -> None:
    parser = argparse.ArgumentParser(description="Second-pass combined upgrade backtest")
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
