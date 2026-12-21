"""
Migration: add subnet metadata columns to subnets table.

Run once:
  docker exec tao_pipeline python -m src.db.migrate_subnet_meta
"""
from __future__ import annotations
import logging
from src.db.connection import get_session

log = logging.getLogger(__name__)

MIGRATIONS = [
    "ALTER TABLE subnets ADD COLUMN IF NOT EXISTS registration_timestamp TIMESTAMPTZ",
    "ALTER TABLE subnets ADD COLUMN IF NOT EXISTS active_validators SMALLINT",
    "ALTER TABLE subnets ADD COLUMN IF NOT EXISTS active_miners SMALLINT",
    "ALTER TABLE subnets ADD COLUMN IF NOT EXISTS active_keys SMALLINT",
    "ALTER TABLE subnets ADD COLUMN IF NOT EXISTS tempo SMALLINT",
    "ALTER TABLE subnets ADD COLUMN IF NOT EXISTS immunity_period INTEGER",
    "ALTER TABLE subnets ADD COLUMN IF NOT EXISTS registration_cost_tao NUMERIC(36,9)",
    "ALTER TABLE subnets ADD COLUMN IF NOT EXISTS github_url VARCHAR(256)",
    "ALTER TABLE subnets ADD COLUMN IF NOT EXISTS website_url VARCHAR(256)",
    "ALTER TABLE subnets ADD COLUMN IF NOT EXISTS description TEXT",
    "ALTER TABLE subnets ADD COLUMN IF NOT EXISTS category VARCHAR(64)",
    "ALTER TABLE subnets ADD COLUMN IF NOT EXISTS meta_updated_at TIMESTAMPTZ",
]


def run():
    logging.basicConfig(level=logging.INFO)
    from sqlalchemy import text
    with get_session() as session:
        for sql in MIGRATIONS:
            session.execute(text(sql))
            log.info("OK: %s", sql[:60])
    log.info("Migration complete.")


if __name__ == "__main__":
    run()
