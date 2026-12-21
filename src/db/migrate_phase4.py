"""
Phase 4 DB migration — adds yield columns to subnet_scores.

Run once inside the pipeline container:
    docker exec tao_pipeline python -m src.db.migrate_phase4

Uses ADD COLUMN IF NOT EXISTS so it's safe to re-run.
"""

from __future__ import annotations

import logging

from sqlalchemy import text

from src.db.connection import engine

log = logging.getLogger(__name__)


COLUMN_MIGRATIONS = [
    # Trailing APY computed from emission_tao_per_day / tao_reserve
    "ALTER TABLE subnet_scores ADD COLUMN IF NOT EXISTS emission_yield_7d  NUMERIC(10,4)",
    "ALTER TABLE subnet_scores ADD COLUMN IF NOT EXISTS emission_yield_30d NUMERIC(10,4)",
    # Parabolic score boosted by yield: parabolic × (1 + clip(apy/100, 0, 0.5))
    "ALTER TABLE subnet_scores ADD COLUMN IF NOT EXISTS yield_adjusted_score NUMERIC(7,3)",
    # Taoflow EMA: 30-day half-life EMA of net_tao_flow_24h
    # ema_30d: current EMA value (TAO/day net inflow smoothed)
    # ema_slope: (ema_now - ema_7d_ago) / 7 — positive = accelerating inflows
    "ALTER TABLE subnet_scores ADD COLUMN IF NOT EXISTS flow_ema_30d   NUMERIC(36,9)",
    "ALTER TABLE subnet_scores ADD COLUMN IF NOT EXISTS flow_ema_slope NUMERIC(20,9)",
]


def run() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    with engine.begin() as conn:
        for stmt in COLUMN_MIGRATIONS:
            log.info("  %s", stmt)
            conn.execute(text(stmt))
    log.info("Phase 4 migration complete.")


if __name__ == "__main__":
    run()
