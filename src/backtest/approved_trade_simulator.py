"""
Approved Trade Simulator

Chart-safe simulator for the approved stack:
  - A  : delayed confirm 3d, Trail-25
  - N2 : N2-v3 early momentum filter, V4 exit
  - C1 : unchanged entry, 50% take-profit at +25x, Trail-25 on remainder

Important portfolio rule:
  - one open trade per (strategy, netuid)
  - overlaps across different strategies are allowed
    (for example A and C1 on the same subnet can coexist, matching charts)

Output:
  data/backtest/approved_strategy_trades.csv

Usage:
  python -m src.backtest.approved_trade_simulator
"""

from __future__ import annotations

import argparse
import csv
import logging
import math
import os
import sys
from dataclasses import dataclass
from pathlib import Path

import pandas as pd
from sqlalchemy import create_engine

log = logging.getLogger(__name__)
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
    stream=sys.stdout,
)

OUTPUT_DIR = Path("data/backtest")
OUTPUT_CSV = OUTPUT_DIR / "approved_strategy_trades.csv"
POOL_EXIT_MAX = 150_000.0
SIZE_BY_STRATEGY = {"A": 1.0, "N2": 0.5, "C1": 0.5}
APPROVED_EXIT_BY_STRATEGY = {"A": "V0", "N2": "V4", "C1": "V0"}
C1_TAKE_PROFIT_RETURN = 25.0
C1_TAKE_PROFIT_FRACTION = 0.5


@dataclass
class ApprovedTrade:
    strategy: str
    netuid: int
    entry_date: pd.Timestamp
    entry_price: float
    size_tao: float
    alpha_qty: float
    trail_high: float
    trail_pct: float
    days_held: int = 0
    realized_tao: float = 0.0
    partial_take_profit_done: bool = False
    exit_date: pd.Timestamp | None = None
    exit_price: float | None = None
    exit_reason: str = ""
    closed: bool = False

    @property
    def pnl_tao(self) -> float:
        if self.exit_price is None:
            return 0.0
        return self.realized_tao + self.alpha_qty * self.exit_price - self.size_tao

    @property
    def pnl_pct(self) -> float:
        return self.pnl_tao / self.size_tao * 100 if self.size_tao > 0 else 0.0

    @property
    def status(self) -> str:
        return "Open" if self.exit_reason == "STILL_OPEN" else "Closed"


def _engine(db_host: str, db_port: int, db_user: str, db_pass: str, db_name: str):
    return create_engine(
        f"postgresql://{db_user}:{db_pass}@{db_host}:{db_port}/{db_name}",
        pool_pre_ping=True,
    )


def _extract_signals(entries: pd.DataFrame, strategy: str) -> list[dict]:
    return [
        {"date": d, "netuid": int(n), "strategy": strategy}
        for (d, n), v in entries.stack().items() if v
    ]


def _build_score_lookup(scores: pd.DataFrame) -> dict[tuple, float]:
    lookup: dict[tuple, float] = {}
    for _, row in scores.iterrows():
        lookup[(row["checkpoint_date"], int(row["netuid"]))] = float(row["parabolic_score"] or 0)
    return lookup


def _score_at_date(lookup: dict, date: pd.Timestamp, netuid: int) -> float | None:
    for delta in range(14):
        d = date - pd.Timedelta(days=delta)
        if (d, netuid) in lookup:
            return lookup[(d, netuid)]
    return None


def _open_trade(strategy: str, netuid: int, entry_date: pd.Timestamp, entry_price: float) -> ApprovedTrade:
    size_tao = SIZE_BY_STRATEGY[strategy]
    return ApprovedTrade(
        strategy=strategy,
        netuid=netuid,
        entry_date=entry_date,
        entry_price=entry_price,
        size_tao=size_tao,
        alpha_qty=size_tao / entry_price,
        trail_high=entry_price,
        trail_pct=0.25,
    )


def _maybe_apply_c1_take_profit(trade: ApprovedTrade, price: float) -> None:
    if trade.strategy != "C1" or trade.partial_take_profit_done:
        return
    trigger_price = trade.entry_price * (1 + C1_TAKE_PROFIT_RETURN)
    if price < trigger_price:
        return

    sold_alpha = trade.alpha_qty * C1_TAKE_PROFIT_FRACTION
    trade.alpha_qty -= sold_alpha
    trade.realized_tao += sold_alpha * trigger_price
    trade.partial_take_profit_done = True


def _apply_exit_logic(
    trade: ApprovedTrade,
    date: pd.Timestamp,
    price: float,
    reserve: float | None,
    score_lookup: dict,
) -> bool:
    if reserve is not None and reserve > POOL_EXIT_MAX:
        trade.exit_date = date
        trade.exit_price = price
        trade.exit_reason = "POOL_EXIT"
        trade.closed = True
        return True

    if trade.strategy == "N2" and trade.days_held > 0 and trade.days_held % 7 == 0:
        score = _score_at_date(score_lookup, date, trade.netuid)
        if score is not None and score < 45:
            trade.trail_pct = 0.15

    if trade.strategy == "C1" and APPROVED_EXIT_BY_STRATEGY.get("C1") == "V1":
        if trade.days_held >= 30 and price >= trade.entry_price * 1.50:
            trade.trail_pct = 0.35

    _maybe_apply_c1_take_profit(trade, price)

    if price > trade.trail_high:
        trade.trail_high = price

    if price <= trade.trail_high * (1 - trade.trail_pct):
        trade.exit_date = date
        trade.exit_price = price
        trade.exit_reason = "TRAIL_STOP"
        trade.closed = True
        return True

    return False


def _write_csv(trades: list[ApprovedTrade], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = []
    for t in trades:
        rows.append({
            "strategy": t.strategy,
            "netuid": t.netuid,
            "entry_date": str(t.entry_date.date()),
            "exit_date": str(t.exit_date.date()) if t.exit_date is not None else "",
            "entry_price": round(t.entry_price, 8),
            "exit_price": round(t.exit_price, 8) if t.exit_price is not None else "",
            "size_tao": t.size_tao,
            "pnl": round(t.pnl_tao, 8),
            # Keep same unit convention as existing chart loaders: decimal return,
            # e.g. -0.3030 for -30.30%.
            "return_pct": round(t.pnl_pct / 100, 6),
            "status": t.status,
            "exit_reason": t.exit_reason,
            "realized_tao": round(t.realized_tao, 8),
            "partial_take_profit": t.partial_take_profit_done,
        })
    with open(path, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()) if rows else [
            "strategy", "netuid", "entry_date", "exit_date", "entry_price", "exit_price",
            "size_tao", "pnl", "return_pct", "status", "exit_reason",
            "realized_tao", "partial_take_profit",
        ])
        writer.writeheader()
        writer.writerows(rows)
    log.info("Saved %d approved trades to %s", len(rows), path)


def _print_summary(trades: list[ApprovedTrade]) -> None:
    if not trades:
        log.info("No approved trades generated.")
        return
    total_tao = sum(t.pnl_tao for t in trades)
    wins = [t for t in trades if t.pnl_tao > 0]
    losses = [t for t in trades if t.pnl_tao <= 0]
    win_rate = len(wins) / len(trades) * 100 if trades else 0.0
    pnls = [t.pnl_tao for t in trades]
    mean = sum(pnls) / len(pnls)
    std = math.sqrt(sum((p - mean) ** 2 for p in pnls) / max(len(pnls) - 1, 1))
    sharpe = mean / std if std > 0 else None

    log.info("")
    log.info("=" * 70)
    log.info("APPROVED TRADE SIMULATOR")
    log.info("=" * 70)
    log.info("  Trades:      %d", len(trades))
    log.info("  Win rate:    %.1f%%", win_rate)
    log.info("  Total TAO:   %+.2f", total_tao)
    log.info("  Sharpe:      %s", f"{sharpe:.3f}" if sharpe is not None else "n/a")
    log.info("  By strategy: A=%d N2=%d C1=%d",
             sum(1 for t in trades if t.strategy == "A"),
             sum(1 for t in trades if t.strategy == "N2"),
             sum(1 for t in trades if t.strategy == "C1"))


def run(
    db_host: str = "localhost",
    db_port: int = 5432,
    db_user: str = "tao",
    db_pass: str = "",
    db_name: str = "tao_fund",
    output_csv: Path = OUTPUT_CSV,
) -> None:
    eng = _engine(db_host, db_port, db_user, db_pass, db_name)
    from src.backtest.approved_strategy import build_approved_entries
    from src.backtest.hybrid_backtest import load_prices, load_reserves, load_scores

    log.info("Loading data…")
    prices = load_prices(eng)
    reserves = load_reserves(eng, prices.index)
    scores = load_scores(eng)
    score_lookup = _build_score_lookup(scores)

    log.info("Building approved entries…")
    entries_a, entries_n2, entries_c1 = build_approved_entries(scores, prices, reserves)
    signals = (
        _extract_signals(entries_a, "A") +
        _extract_signals(entries_n2, "N2") +
        _extract_signals(entries_c1, "C1")
    )
    signals.sort(key=lambda s: (s["date"], s["strategy"], s["netuid"]))

    entries_by_date: dict[pd.Timestamp, list[dict]] = {}
    for sig in signals:
        entries_by_date.setdefault(sig["date"], []).append(sig)

    open_positions: dict[tuple[str, int], ApprovedTrade] = {}
    closed_trades: list[ApprovedTrade] = []

    for d in prices.index:
        # entries first, matching prior backtests where entry can happen at that day's close/price
        for sig in entries_by_date.get(d, []):
            key = (sig["strategy"], sig["netuid"])
            if key in open_positions:
                continue
            netuid = sig["netuid"]
            if netuid not in prices.columns:
                continue
            px = prices.at[d, netuid] if d in prices.index else None
            if px is None or pd.isna(px) or float(px) <= 0:
                continue
            open_positions[key] = _open_trade(sig["strategy"], netuid, d, float(px))

        for key in list(open_positions.keys()):
            trade = open_positions[key]
            netuid = trade.netuid
            price = prices.at[d, netuid] if netuid in prices.columns and d in prices.index else None
            if price is None or pd.isna(price) or float(price) <= 0:
                trade.days_held += 1
                continue
            reserve = None
            if netuid in reserves.columns and d in reserves.index:
                rv = reserves.at[d, netuid]
                reserve = float(rv) if pd.notna(rv) else None
            closed = _apply_exit_logic(trade, d, float(price), reserve, score_lookup)
            if closed:
                closed_trades.append(trade)
                del open_positions[key]
            else:
                trade.days_held += 1

    last_date = prices.index[-1]
    for key, trade in list(open_positions.items()):
        last_price = prices.at[last_date, trade.netuid] if trade.netuid in prices.columns else None
        if last_price is None or pd.isna(last_price) or float(last_price) <= 0:
            last_price = trade.entry_price
        trade.exit_date = last_date
        trade.exit_price = float(last_price)
        trade.exit_reason = "STILL_OPEN"
        trade.closed = True
        closed_trades.append(trade)

    closed_trades.sort(key=lambda t: (t.entry_date, t.strategy, t.netuid))
    _print_summary(closed_trades)
    _write_csv(closed_trades, output_csv)


def main() -> None:
    parser = argparse.ArgumentParser(description="Approved non-overlapping trade simulator")
    parser.add_argument("--db-host", default="localhost")
    parser.add_argument("--db-port", type=int, default=5432)
    parser.add_argument("--db-user", default="tao")
    parser.add_argument("--db-name", default="tao_fund")
    parser.add_argument("--output-csv", default=str(OUTPUT_CSV))
    args = parser.parse_args()
    run(
        db_host=args.db_host,
        db_port=args.db_port,
        db_user=args.db_user,
        db_pass=os.environ.get("POSTGRES_PASSWORD", ""),
        db_name=args.db_name,
        output_csv=Path(args.output_csv),
    )


if __name__ == "__main__":
    main()
