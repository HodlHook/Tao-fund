"""
Phase 5 DB migration — metagraph intelligence.

Creates the metagraph_snapshots table and adds vtrust aggregate columns
to subnet_scores.

Run once inside the pipeline container:
    docker exec tao_pipeline python -m src.db.migrate_phase5

Safe to re-run (CREATE TABLE IF NOT EXISTS + ADD COLUMN IF NOT EXISTS).
"""

from __future__ import annotations

import logging

from sqlalchemy import text

from src.db.connection import engine

log = logging.getLogger(__name__)

CREATE_METAGRAPH_TABLE = """
CREATE TABLE IF NOT EXISTS metagraph_snapshots (
    id                  BIGSERIAL PRIMARY KEY,
    netuid              SMALLINT    NOT NULL,
    uid                 SMALLINT    NOT NULL,
    hotkey              VARCHAR(64),
    block_number        BIGINT      NOT NULL,

    -- Core metagraph signals (0–1 floats)
    vtrust              NUMERIC(20, 18),
    trust               NUMERIC(20, 18),
    consensus           NUMERIC(20, 18),
    incentive           NUMERIC(20, 18),
    dividends           NUMERIC(20, 18),

    -- Status
    rank                SMALLINT,
    active              BOOLEAN,
    validator_permit    BOOLEAN,
    is_immune           BOOLEAN,

    -- Income estimates (TAO)
    emission_tao            NUMERIC(20, 9),
    daily_validating_tao    NUMERIC(20, 9),

    fetched_at          TIMESTAMPTZ DEFAULT NOW(),

    CONSTRAINT uq_meta_netuid_uid_block UNIQUE (netuid, uid, block_number)
);
"""

CREATE_INDEXES = [
    "CREATE INDEX IF NOT EXISTS ix_meta_netuid_block  ON metagraph_snapshots (netuid, block_number)",
    "CREATE INDEX IF NOT EXISTS ix_meta_hotkey_block  ON metagraph_snapshots (hotkey, block_number)",
    "CREATE INDEX IF NOT EXISTS ix_meta_fetched_at    ON metagraph_snapshots (fetched_at)",
]

SUBNET_SCORE_COLUMNS = [
    # vtrust aggregates from metagraph
    "ALTER TABLE subnet_scores ADD COLUMN IF NOT EXISTS vtrust_avg         NUMERIC(8,6)",
    "ALTER TABLE subnet_scores ADD COLUMN IF NOT EXISTS vtrust_median      NUMERIC(8,6)",
    "ALTER TABLE subnet_scores ADD COLUMN IF NOT EXISTS metagraph_validators SMALLINT",
    "ALTER TABLE subnet_scores ADD COLUMN IF NOT EXISTS metagraph_miners     SMALLINT",
]

# vtrust column on validator_scores so we can store per-validator vtrust
VALIDATOR_SCORE_COLUMNS = [
    "ALTER TABLE validator_scores ADD COLUMN IF NOT EXISTS vtrust NUMERIC(8,6)",
]


def run() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    with engine.begin() as conn:
        log.info("Creating metagraph_snapshots table...")
        conn.execute(text(CREATE_METAGRAPH_TABLE))
        for idx in CREATE_INDEXES:
            log.info("  %s", idx[:60])
            conn.execute(text(idx))

        log.info("Adding vtrust columns to subnet_scores...")
        for stmt in SUBNET_SCORE_COLUMNS:
            log.info("  %s", stmt)
            conn.execute(text(stmt))

        log.info("Adding vtrust column to validator_scores...")
        for stmt in VALIDATOR_SCORE_COLUMNS:
            log.info("  %s", stmt)
            conn.execute(text(stmt))

    log.info("Phase 5 migration complete.")


if __name__ == "__main__":
    run()
