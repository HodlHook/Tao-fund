"""
Load strategy_c1_trades.csv into the backtest_trades table.

Usage:
    python -m src.backtest.populate_c1_trades
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path

import pandas as pd
from sqlalchemy import text

from src.db.connection import engine, get_session
from src.db.models import BacktestTrade, Base

log = logging.getLogger(__name__)
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", stream=sys.stdout)

CSV_PATH = Path("data/backtest/strategy_c1_trades.csv")


def run():
    df = pd.read_csv(CSV_PATH)
    log.info("Loaded %d rows from %s", len(df), CSV_PATH)

    rows = []
    for _, r in df.iterrows():
        entry_ts = pd.Timestamp(r["Entry Timestamp"])
        exit_ts  = pd.Timestamp(r["Exit Timestamp"]) if pd.notna(r.get("Exit Timestamp")) else None
        rows.append(BacktestTrade(
            strategy    = "C1",
            netuid      = int(r["Column"]),
            entry_date  = entry_ts.date(),
            exit_date   = exit_ts.date() if exit_ts else None,
            entry_price = float(r["Avg Entry Price"]),
            exit_price  = float(r["Avg Exit Price"]) if pd.notna(r.get("Avg Exit Price")) else None,
            size_tao    = 0.5,
            pnl         = float(r["PnL"]) if pd.notna(r.get("PnL")) else None,
            return_pct  = float(r["Return"]) if pd.notna(r.get("Return")) else None,
            status      = str(r["Status"]),
        ))

    inserted = 0
    with get_session() as session:
        for row in rows:
            result = session.execute(text("""
                INSERT INTO backtest_trades
                    (strategy, netuid, entry_date, exit_date, entry_price, exit_price,
                     size_tao, pnl, return_pct, status)
                VALUES
                    (:strategy, :netuid, :entry_date, :exit_date, :entry_price, :exit_price,
                     :size_tao, :pnl, :return_pct, :status)
                ON CONFLICT ON CONSTRAINT uq_bt_strategy_netuid_entry DO NOTHING
            """), {
                "strategy":    row.strategy,
                "netuid":      row.netuid,
                "entry_date":  row.entry_date,
                "exit_date":   row.exit_date,
                "entry_price": row.entry_price,
                "exit_price":  row.exit_price,
                "size_tao":    row.size_tao,
                "pnl":         row.pnl,
                "return_pct":  row.return_pct,
                "status":      row.status,
            })
            inserted += result.rowcount
        session.commit()

    log.info("Inserted %d C1 trades (skipped %d duplicates)", inserted, len(rows) - inserted)


if __name__ == "__main__":
    run()
