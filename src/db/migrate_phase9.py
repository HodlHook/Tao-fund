"""
Phase 9 migration — Subnet social links + Notes.

Adds:
  - subnets.discord_url, subnets.twitter_url  (from TaoStats API / curated JSON)
  - subnet_notes table  (user notes per subnet — create/update/delete)

Run once:
  docker exec tao_pipeline python -m src.db.migrate_phase9
"""

from __future__ import annotations

import logging

from sqlalchemy import text

from src.db.connection import get_session

log = logging.getLogger(__name__)
logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

_ALTER_STMTS = [
    "ALTER TABLE subnets ADD COLUMN IF NOT EXISTS discord_url VARCHAR(256)",
    "ALTER TABLE subnets ADD COLUMN IF NOT EXISTS twitter_url VARCHAR(256)",
]

_CREATE_NOTES_TABLE = """
CREATE TABLE IF NOT EXISTS subnet_notes (
    id          BIGSERIAL PRIMARY KEY,
    netuid      SMALLINT NOT NULL REFERENCES subnets(netuid) ON DELETE CASCADE,
    content     TEXT NOT NULL,
    created_at  TIMESTAMPTZ DEFAULT NOW(),
    updated_at  TIMESTAMPTZ DEFAULT NOW()
)
"""

_CREATE_NOTES_INDEX = """
CREATE INDEX IF NOT EXISTS ix_subnet_notes_netuid ON subnet_notes (netuid, created_at DESC)
"""


def run():
    with get_session() as session:
        for stmt in _ALTER_STMTS:
            log.info("  %s", stmt)
            session.execute(text(stmt))
        log.info("Creating subnet_notes table...")
        session.execute(text(_CREATE_NOTES_TABLE))
        log.info("Creating subnet_notes index...")
        session.execute(text(_CREATE_NOTES_INDEX))
    log.info("Phase 9 migration complete.")


if __name__ == "__main__":
    run()
