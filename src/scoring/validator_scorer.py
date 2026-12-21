"""
Phase 3B — Validator scoring engine.

Computes a composite "smart money" score for each tracked validator.
Score is based on their global ranking signals, not historical trade timing
(timing data requires weeks of snapshots to build up — this is the bootstrap score).

Score components:
  - Alpha rank percentile (40%): lower rank = better. Rank 1 → ~100, rank 200 → ~0.
  - Dominance score (30%): % of total network stake. Normalized 0-100.
  - Breadth score (20%): active_subnets count. More subnets = more informed.
  - Activity score (10%): non-zero alpha stake as proxy for engagement.

Writes to validator_scores table keyed by (hotkey, netuid=0, block_number).
netuid=0 = global score (not per-subnet).
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone

import numpy as np
from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from src.db.models import Validator, ValidatorScore

log = logging.getLogger(__name__)

# Tier thresholds (applied to composite score)
TIER_ELITE  = 70   # Tier 1 — "smart money" insiders
TIER_STRONG = 55   # Tier 2
TIER_AVG    = 40   # Tier 3
# < 40 → Tier 4


def _percentile_rank(value: float, values: list[float], ascending: bool = True) -> float:
    """
    Return percentile rank of `value` in `values` as 0-100.
    ascending=True: lower value = higher score (e.g. rank 1 is best).
    ascending=False: higher value = higher score (e.g. dominance).
    """
    if not values:
        return 50.0
    arr = np.array(values, dtype=float)
    if ascending:
        # Score = (1 - percentile) * 100 so rank 1 scores highest
        pct = np.sum(arr < value) / len(arr)
        return float(round((1 - pct) * 100, 2))
    else:
        pct = np.sum(arr <= value) / len(arr)
        return float(round(pct * 100, 2))


def score_all_validators(session: Session, current_block: int | None = None) -> int:
    """
    Compute and store validator scores for all tracked validators with ranking data.
    Returns number of rows written.
    """
    now = datetime.now(timezone.utc)

    if current_block is None:
        result = session.execute(
            text("SELECT MAX(block_number) FROM validator_stake_snapshots")
        ).scalar()
        current_block = result or 0

    # Load all validators with rank data
    validators = session.execute(
        select(Validator).where(Validator.alpha_rank.isnot(None))
    ).scalars().all()

    if not validators:
        log.warning("No validators with alpha_rank data — skipping validator scoring")
        return 0

    # Extract population vectors for percentile computation
    all_alpha_ranks = [v.alpha_rank for v in validators if v.alpha_rank is not None]
    all_dominances = [float(v.dominance or 0) for v in validators]
    all_active_subnets = [v.active_subnets or 0 for v in validators]
    all_alpha_stakes = [float(v.global_alpha_stake_tao or 0) for v in validators]

    rows_written = 0

    for v in validators:
        alpha_rank = v.alpha_rank or 999

        # ── Component 1: Alpha rank score (40%) ──────────────────────────────
        rank_score = _percentile_rank(alpha_rank, all_alpha_ranks, ascending=True)

        # ── Component 2: Dominance score (30%) ──────────────────────────────
        dominance = float(v.dominance or 0)
        dom_score = _percentile_rank(dominance, all_dominances, ascending=False)

        # ── Component 3: Breadth score (20%) ─────────────────────────────────
        # More active subnets = broader signal reach
        active = v.active_subnets or 0
        breadth_score = _percentile_rank(active, all_active_subnets, ascending=False)

        # ── Component 4: Activity score (10%) ────────────────────────────────
        stake = float(v.global_alpha_stake_tao or 0)
        activity_score = _percentile_rank(stake, all_alpha_stakes, ascending=False)

        # ── Composite ─────────────────────────────────────────────────────────
        composite = (
            rank_score    * 0.40 +
            dom_score     * 0.30 +
            breadth_score * 0.20 +
            activity_score * 0.10
        )

        tier = (
            1 if composite >= TIER_ELITE  else
            2 if composite >= TIER_STRONG else
            3 if composite >= TIER_AVG    else
            4
        )

        stmt = (
            pg_insert(ValidatorScore)
            .values(
                validator_hotkey=v.hotkey,
                netuid=0,  # global score
                block_number=current_block,
                composite_score=round(composite, 3),
                tier=tier,
                performance_score=round(rank_score, 3),
                drawdown_score=round(dom_score, 3),
                timing_score=round(breadth_score, 3),
                smart_money_lag_score=round(activity_score, 3),
                activity_quality_score=round(activity_score, 3),
                emissions_per_stake=None,
                max_drawdown_depth=None,
                relative_conviction=None,
                smart_money_lag_days=None,
                scored_at=now,
            )
            .on_conflict_do_update(
                constraint="uq_vsc_hotkey_netuid_block",
                set_={
                    "composite_score": round(composite, 3),
                    "tier": tier,
                    "performance_score": round(rank_score, 3),
                    "drawdown_score": round(dom_score, 3),
                    "timing_score": round(breadth_score, 3),
                    "activity_quality_score": round(activity_score, 3),
                    "scored_at": now,
                },
            )
        )
        session.execute(stmt)
        rows_written += 1

    log.info(
        "Validator scores computed: %d validators. "
        "Tier 1 (≥70): %d  Tier 2 (≥55): %d",
        rows_written,
        sum(1 for v in validators if v.alpha_rank is not None and
            _percentile_rank(v.alpha_rank, all_alpha_ranks, True) * 0.40 +
            _percentile_rank(float(v.dominance or 0), all_dominances, False) * 0.30 >= TIER_ELITE * 0.70),
        0,
    )
    return rows_written
