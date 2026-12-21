"""
Phase 8 migration — Registration Intelligence.

Adds:
  - subnet_reg_cost_snapshots table  (per-epoch reg cost history)
  - subnet_scores.reg_cost_trend     (% change vs 30d avg, +ve = rising demand)
  - subnet_pool_snapshots.net_tao_flow_7d / net_tao_flow_30d are already columns
    (just never populated) — no migration needed for those
"""

from __future__ import annotations

import logging

from sqlalchemy import text

from src.db.connection import get_session

log = logging.getLogger(__name__)
logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

_CREATE_TABLE = """
CREATE TABLE IF NOT EXISTS subnet_reg_cost_snapshots (
    id              BIGSERIAL PRIMARY KEY,
    netuid          SMALLINT NOT NULL,
    block_number    BIGINT NOT NULL,
    reg_cost_tao    NUMERIC(36, 9),      -- subnet slot registration cost
    neuron_cost_tao NUMERIC(36, 9),      -- per-neuron burn cost
    fetched_at      TIMESTAMPTZ DEFAULT NOW(),
    CONSTRAINT uq_regcost_netuid_block UNIQUE (netuid, block_number)
);
CREATE INDEX IF NOT EXISTS ix_regcost_netuid_block ON subnet_reg_cost_snapshots (netuid, block_number DESC);
"""

_ALTER_STMTS = [
    "ALTER TABLE subnet_scores ADD COLUMN IF NOT EXISTS reg_cost_trend NUMERIC(10,4)",
]


def run():
    with get_session() as session:
        log.info("Creating subnet_reg_cost_snapshots table...")
        session.execute(text(_CREATE_TABLE))
        log.info("Adding reg_cost_trend to subnet_scores...")
        for stmt in _ALTER_STMTS:
            log.info("  %s", stmt)
            session.execute(text(stmt))
    log.info("Phase 8 migration complete.")


if __name__ == "__main__":
    run()
