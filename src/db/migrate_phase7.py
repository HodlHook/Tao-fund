"""
Phase 7 migration — Cross-Subnet Rotation Tracker.

Adds:
  - subnet_scores.smart_money_exiting  SMALLINT  (count of top-30 validators reducing stake >20%)
  - validator_rotation_signals table   (one row per validator move detected per epoch)
"""

from __future__ import annotations

import logging

from src.db.connection import get_session

log = logging.getLogger(__name__)
logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

_ALTER_STMTS = [
    "ALTER TABLE subnet_scores ADD COLUMN IF NOT EXISTS smart_money_exiting SMALLINT",
]

_CREATE_TABLE = """
CREATE TABLE IF NOT EXISTS validator_rotation_signals (
    id              BIGSERIAL PRIMARY KEY,
    epoch_block     BIGINT NOT NULL,
    validator_hotkey VARCHAR(64) NOT NULL,
    netuid          SMALLINT NOT NULL,
    direction       VARCHAR(8) NOT NULL,   -- 'entering' | 'exiting'
    stake_tao       NUMERIC(36,9),
    prev_stake_tao  NUMERIC(36,9),
    delta_tao       NUMERIC(36,9),
    delta_pct       NUMERIC(10,4),
    alpha_rank      SMALLINT,
    detected_at     TIMESTAMPTZ DEFAULT NOW(),
    CONSTRAINT uq_rotation_val_netuid_epoch
        UNIQUE (validator_hotkey, netuid, epoch_block)
);
"""

_INDEXES = [
    "CREATE INDEX IF NOT EXISTS ix_rot_netuid_epoch  ON validator_rotation_signals (netuid, epoch_block DESC)",
    "CREATE INDEX IF NOT EXISTS ix_rot_hotkey_epoch  ON validator_rotation_signals (validator_hotkey, epoch_block DESC)",
    "CREATE INDEX IF NOT EXISTS ix_rot_detected_at   ON validator_rotation_signals (detected_at DESC)",
]


def run():
    with get_session() as session:
        log.info("Creating validator_rotation_signals table...")
        session.execute(__import__("sqlalchemy").text(_CREATE_TABLE))
        for idx in _INDEXES:
            log.info("  %s", idx[:60])
            session.execute(__import__("sqlalchemy").text(idx))

        log.info("Adding smart_money_exiting column to subnet_scores...")
        for stmt in _ALTER_STMTS:
            log.info("  %s", stmt)
            session.execute(__import__("sqlalchemy").text(stmt))

    log.info("Phase 7 migration complete.")


if __name__ == "__main__":
    run()
