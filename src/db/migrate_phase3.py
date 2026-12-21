"""
Phase 3 DB migration — adds validator ranking columns and consensus_signals table.

Run once:
    python -m src.db.migrate_phase3

Uses ADD COLUMN IF NOT EXISTS so it's safe to re-run.
"""

from __future__ import annotations

import logging

from sqlalchemy import text

from src.db.connection import engine
from src.db.models import Base

log = logging.getLogger(__name__)


COLUMN_MIGRATIONS = [
    # New columns on validators table
    "ALTER TABLE validators ADD COLUMN IF NOT EXISTS alpha_rank SMALLINT",
    "ALTER TABLE validators ADD COLUMN IF NOT EXISTS root_rank SMALLINT",
    "ALTER TABLE validators ADD COLUMN IF NOT EXISTS active_subnets SMALLINT",
    "ALTER TABLE validators ADD COLUMN IF NOT EXISTS dominance NUMERIC(10,4)",
    "ALTER TABLE validators ADD COLUMN IF NOT EXISTS global_alpha_stake_tao NUMERIC(36,9)",
    "ALTER TABLE validators ADD COLUMN IF NOT EXISTS take NUMERIC(10,8)",
    # Index on alpha_rank for fast top-N queries
    "CREATE INDEX IF NOT EXISTS ix_validators_alpha_rank ON validators (alpha_rank)",
]


def run() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    # Create any entirely new tables (consensus_signals, etc.) from models
    log.info("Creating new tables from models (if not exist)...")
    Base.metadata.create_all(bind=engine)

    # Add new columns to existing tables
    with engine.begin() as conn:
        for stmt in COLUMN_MIGRATIONS:
            log.info("  %s", stmt[:80])
            conn.execute(text(stmt))

    log.info("Phase 3 migration complete.")


if __name__ == "__main__":
    run()
