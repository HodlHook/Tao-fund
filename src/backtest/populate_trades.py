"""
Load vbt_trades_full.csv into the backtest_trades table.

Strategy tagging: re-builds entry signal sets from DB (same logic as
hybrid_backtest.py build_buckets), then tags each CSV trade as A or N2
by (entry_date, netuid) membership.

Usage:
    python -m src.backtest.populate_trades
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path

import pandas as pd
from sqlalchemy import text

from src.db.connection import engine, get_session
from src.db.models import BacktestTrade, Base
from src.backtest.hybrid_backtest import build_buckets, load_prices, load_reserves, load_scores

log = logging.getLogger(__name__)
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", stream=sys.stdout)

CSV_PATH = Path("data/backtest/vbt_trades_full.csv")
_SIZE_A  = 1.0
_SIZE_N2 = 0.5


def _build_entry_sets(eng):
    log.info("Loading prices, reserves, scores from DB…")
    prices   = load_prices(eng)
    reserves = load_reserves(eng, prices.index)
    scores   = load_scores(eng)
    entries_A, entries_N2 = build_buckets(scores, prices, reserves)

    a_set = set(
        zip(
            entries_A.stack()[entries_A.stack()].index.get_level_values(0),
            entries_A.stack()[entries_A.stack()].index.get_level_values(1),
        )
    )
    n2_set = set(
        zip(
            entries_N2.stack()[entries_N2.stack()].index.get_level_values(0),
            entries_N2.stack()[entries_N2.stack()].index.get_level_values(1),
        )
    )
    log.info("A signals: %d  N2 signals: %d", len(a_set), len(n2_set))
    return a_set, n2_set


def _tag(row, a_set, n2_set):
    try:
        et  = pd.Timestamp(row["Entry Timestamp"]).normalize()
        nid = int(row["Column"])
        if (et, nid) in a_set:  return "A"
        if (et, nid) in n2_set: return "N2"
    except Exception:
        pass
    return "?"


def run():
    Base.metadata.create_all(bind=engine, tables=[BacktestTrade.__table__])

    if not CSV_PATH.exists():
        log.error("CSV not found: %s", CSV_PATH)
        sys.exit(1)

    df = pd.read_csv(CSV_PATH)
    log.info("Loaded %d trades from CSV", len(df))

    a_set, n2_set = _build_entry_sets(engine)

    df["bucket"] = df.apply(_tag, axis=1, a_set=a_set, n2_set=n2_set)
    untagged = (df["bucket"] == "?").sum()
    if untagged:
        log.warning("%d trades could not be tagged (marked '?') — they will be skipped", untagged)

    df = df[df["bucket"] != "?"].copy()

    inserted = 0
    skipped  = 0

    with get_session() as session:
        for _, row in df.iterrows():
            entry_dt = pd.Timestamp(row["Entry Timestamp"]).date()
            exit_raw  = row["Exit Timestamp"]
            exit_dt   = pd.Timestamp(exit_raw).date() if pd.notna(exit_raw) else None
            exit_price = float(row["Avg Exit Price"]) if pd.notna(row["Avg Exit Price"]) else None
            pnl        = float(row["PnL"])        if pd.notna(row["PnL"])        else None
            ret        = float(row["Return"])     if pd.notna(row["Return"])     else None
            status     = str(row["Status"])

            # size_tao: infer from bucket (CSV Size is in alpha tokens, not TAO)
            size_tao = _SIZE_A if row["bucket"] == "A" else _SIZE_N2

            try:
                session.execute(
                    text("""
                        INSERT INTO backtest_trades
                            (strategy, netuid, entry_date, exit_date,
                             entry_price, exit_price, size_tao, pnl, return_pct, status)
                        VALUES
                            (:strategy, :netuid, :entry_date, :exit_date,
                             :entry_price, :exit_price, :size_tao, :pnl, :return_pct, :status)
                        ON CONFLICT (strategy, netuid, entry_date) DO NOTHING
                    """),
                    {
                        "strategy":    row["bucket"],
                        "netuid":      int(row["Column"]),
                        "entry_date":  entry_dt,
                        "exit_date":   exit_dt,
                        "entry_price": float(row["Avg Entry Price"]),
                        "exit_price":  exit_price,
                        "size_tao":    size_tao,
                        "pnl":         pnl,
                        "return_pct":  ret,
                        "status":      status,
                    },
                )
                inserted += 1
            except Exception as exc:
                log.warning("Row skipped: %s", exc)
                skipped += 1

    log.info("Done. Inserted: %d  Skipped: %d", inserted, skipped)


if __name__ == "__main__":
    run()
