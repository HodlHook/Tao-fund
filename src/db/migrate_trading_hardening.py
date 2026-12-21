"""
Trading hardening migration.

Adds:
  - C1 partial take-profit state on backtest_trades.
  - trade_execution_ledger audit table for approved inserts and future real fills.

Run once:
  python -m src.db.migrate_trading_hardening
"""

from __future__ import annotations

import logging

from sqlalchemy import text

from src.db.connection import get_session

log = logging.getLogger(__name__)
logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

_ALTER_BACKTEST_TRADES = [
    "ALTER TABLE backtest_trades ADD COLUMN IF NOT EXISTS realized_tao DOUBLE PRECISION DEFAULT 0",
    "ALTER TABLE backtest_trades ADD COLUMN IF NOT EXISTS remaining_alpha_qty DOUBLE PRECISION",
    "ALTER TABLE backtest_trades ADD COLUMN IF NOT EXISTS partial_take_profit BOOLEAN DEFAULT FALSE",
    "ALTER TABLE backtest_trades ADD COLUMN IF NOT EXISTS partial_take_profit_date DATE",
    "ALTER TABLE backtest_trades ADD COLUMN IF NOT EXISTS partial_take_profit_price DOUBLE PRECISION",
]

_CREATE_LEDGER = """
CREATE TABLE IF NOT EXISTS trade_execution_ledger (
    id BIGSERIAL PRIMARY KEY,
    trade_id INTEGER REFERENCES backtest_trades(id) ON DELETE SET NULL,
    strategy VARCHAR(8) NOT NULL,
    netuid SMALLINT NOT NULL,
    action VARCHAR(24) NOT NULL,
    status VARCHAR(24) NOT NULL,
    requested_size_tao DOUBLE PRECISION,
    requested_price DOUBLE PRECISION,
    filled_size_tao DOUBLE PRECISION,
    filled_price DOUBLE PRECISION,
    operator VARCHAR(96),
    approval_note TEXT,
    tx_hash VARCHAR(128),
    error_message TEXT,
    event_payload JSON,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS ix_tel_status_created ON trade_execution_ledger (status, created_at);
CREATE INDEX IF NOT EXISTS ix_tel_trade_id ON trade_execution_ledger (trade_id);
CREATE INDEX IF NOT EXISTS ix_tel_netuid_strategy ON trade_execution_ledger (netuid, strategy);
"""


def run() -> None:
    with get_session() as session:
        for stmt in _ALTER_BACKTEST_TRADES:
            log.info("  %s", stmt)
            session.execute(text(stmt))
        log.info("Creating trade_execution_ledger table...")
        session.execute(text(_CREATE_LEDGER))
    log.info("Trading hardening migration complete.")


if __name__ == "__main__":
    run()
