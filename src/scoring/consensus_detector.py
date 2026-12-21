"""
Phase 3D — Consensus signal detector.

Detects when multiple top-ranked validators are staked in the same subnet
that also has a high parabolic score — the "smart money confluence" signal.

Logic:
  1. Get the latest validator stakes for all top validators (alpha_rank <= 30).
  2. For each subnet with parabolic_score >= MIN_PARABOLIC_SCORE, count how many
     top validators are staked there.
  3. If count >= MIN_VALIDATOR_COUNT → emit a ConsensusSignal.

Signal strength formula:
  strength = min(100, (validator_count / 5) * 50 + parabolic_score * 0.5)

Combined conviction score (for UI):
  combined = parabolic_score * (1 + CONSENSUS_BOOST * (validator_count / 5))
  where CONSENSUS_BOOST = 0.5 (50% score amplifier at full confluence)
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone

from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from src.db.models import ConsensusSignal, SubnetScore, Validator, ValidatorStakeSnapshot

log = logging.getLogger(__name__)

# Tunable thresholds
TOP_N_VALIDATORS       = 30    # Only track validators with alpha_rank <= this
MIN_PARABOLIC_SCORE    = 45    # Minimum subnet parabolic score to consider
MIN_VALIDATOR_COUNT    = 2     # Minimum top validators staked to emit signal
CONSENSUS_BOOST        = 0.5   # Max combined-score amplifier
MIN_STAKE_TAO          = 10.0  # Validator must have >= 10 TAO staked to count


def detect_consensus(session: Session, current_block: int | None = None) -> int:
    """
    Run consensus detection and write ConsensusSignal rows for any new signals.
    Returns number of new signals detected.
    """
    now = datetime.now(timezone.utc)

    if current_block is None:
        result = session.execute(
            text("SELECT MAX(block_number) FROM subnet_scores")
        ).scalar()
        current_block = result or 0

    if not current_block:
        log.warning("No scored subnets found — skipping consensus detection")
        return 0

    # ── 1. Get latest parabolic scores ────────────────────────────────────────
    subnet_scores_raw = session.execute(
        text("""
            SELECT DISTINCT ON (netuid)
                netuid, parabolic_score, flow_score, liquidity_score, quality_score, block_number
            FROM subnet_scores
            ORDER BY netuid, block_number DESC
        """)
    ).fetchall()

    score_by_netuid = {
        row.netuid: {
            "parabolic_score": float(row.parabolic_score or 0),
            "block_number": row.block_number,
        }
        for row in subnet_scores_raw
        if row.parabolic_score and float(row.parabolic_score) >= MIN_PARABOLIC_SCORE
    }

    if not score_by_netuid:
        log.info("No subnets above parabolic threshold — no consensus signals")
        return 0

    # ── 2. Get top validators with their current subnet stakes ───────────────
    # Join validators → validator_stake_snapshots at the latest block per hotkey
    top_validators = session.execute(
        text("""
            SELECT hotkey, alpha_rank, name, dominance
            FROM validators
            WHERE alpha_rank IS NOT NULL AND alpha_rank <= :top_n
            ORDER BY alpha_rank ASC
        """),
        {"top_n": TOP_N_VALIDATORS},
    ).fetchall()

    if not top_validators:
        log.info("No top validators in DB yet — run validator_ingest first")
        return 0

    top_hotkeys = [row.hotkey for row in top_validators]
    validator_meta = {row.hotkey: row for row in top_validators}

    # Get latest stake snapshot per (hotkey, netuid)
    stakes_raw = session.execute(
        text("""
            SELECT DISTINCT ON (validator_hotkey, netuid)
                validator_hotkey, netuid, stake_tao
            FROM validator_stake_snapshots
            WHERE validator_hotkey = ANY(:hotkeys)
            ORDER BY validator_hotkey, netuid, block_number DESC
        """),
        {"hotkeys": top_hotkeys},
    ).fetchall()

    # Build: netuid → list of (hotkey, stake_tao)
    subnet_to_validators: dict[int, list[dict]] = {}
    for row in stakes_raw:
        if (row.stake_tao or 0) < MIN_STAKE_TAO:
            continue
        netuid = row.netuid
        if netuid == 0:
            continue  # skip root network
        subnet_to_validators.setdefault(netuid, []).append({
            "hotkey": row.validator_hotkey,
            "stake_tao": float(row.stake_tao or 0),
        })

    # ── 3. Detect confluence ──────────────────────────────────────────────────
    signals_written = 0

    for netuid, parabolic_info in score_by_netuid.items():
        validators_here = subnet_to_validators.get(netuid, [])
        count = len(validators_here)

        if count < MIN_VALIDATOR_COUNT:
            continue

        parabolic_score = parabolic_info["parabolic_score"]
        total_stake = sum(v["stake_tao"] for v in validators_here)
        hotkeys = [v["hotkey"] for v in validators_here]

        # Signal strength: 0-100 based on validator count and parabolic score
        strength = min(100.0, (count / 5) * 50 + parabolic_score * 0.5)

        # Aggregate conviction across all participating validators
        aggregate_conviction = sum(
            float(validator_meta[hk].dominance or 0) for hk in hotkeys
            if hk in validator_meta
        )

        log.info(
            "Consensus signal: netuid=%d  validators=%d  parabolic=%.1f  strength=%.1f  stake=%.0f TAO",
            netuid, count, parabolic_score, strength, total_stake,
        )

        stmt = (
            pg_insert(ConsensusSignal)
            .values(
                netuid=netuid,
                block_number=current_block,
                validator_count=count,
                validator_hotkeys=json.dumps(hotkeys),
                aggregate_conviction=round(aggregate_conviction, 4),
                signal_strength=round(strength, 3),
                window_days=7,
                detected_at=now,
            )
            .on_conflict_do_nothing()
        )
        session.execute(stmt)
        signals_written += 1

    log.info(
        "Consensus detection complete: %d signals from %d subnets checked, "
        "%d top validators tracked",
        signals_written, len(score_by_netuid), len(top_validators),
    )
    return signals_written


def get_consensus_for_subnet(session: Session, netuid: int) -> dict | None:
    """
    Return the latest consensus signal for a subnet, if any.
    Used by the API to enrich subnet detail responses.
    """
    row = session.execute(
        text("""
            SELECT
                netuid, validator_count, validator_hotkeys,
                aggregate_conviction, signal_strength, detected_at
            FROM consensus_signals
            WHERE netuid = :netuid
            ORDER BY detected_at DESC
            LIMIT 1
        """),
        {"netuid": netuid},
    ).fetchone()

    if not row:
        return None

    # Enrich with validator names
    hotkeys = json.loads(row.validator_hotkeys or "[]")
    validators_info = []
    for hk in hotkeys[:10]:  # cap at 10 for response size
        v = session.execute(
            text("SELECT name, alpha_rank, dominance FROM validators WHERE hotkey = :hk"),
            {"hk": hk},
        ).fetchone()
        validators_info.append({
            "hotkey": hk[:16] + "…",
            "name": v.name if v else None,
            "alpha_rank": v.alpha_rank if v else None,
            "dominance": float(v.dominance) if v and v.dominance else None,
        })

    return {
        "validator_count": row.validator_count,
        "signal_strength": float(row.signal_strength or 0),
        "aggregate_conviction": float(row.aggregate_conviction or 0),
        "validators": validators_info,
        "detected_at": row.detected_at.isoformat() if row.detected_at else None,
    }


def get_all_consensus_signals(session: Session) -> dict[int, dict]:
    """
    Return latest consensus signal for every subnet that has one.
    Keyed by netuid. Used by the leaderboard to enrich all rows in one query.
    """
    rows = session.execute(
        text("""
            SELECT DISTINCT ON (netuid)
                netuid, validator_count, signal_strength, detected_at
            FROM consensus_signals
            ORDER BY netuid, detected_at DESC
        """)
    ).fetchall()

    return {
        row.netuid: {
            "validator_count": row.validator_count,
            "signal_strength": float(row.signal_strength or 0),
            "detected_at": row.detected_at.isoformat() if row.detected_at else None,
        }
        for row in rows
    }
