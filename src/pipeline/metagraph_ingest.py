"""
Phase 5A — Metagraph ingestion.

Fetches per-neuron vtrust, trust, consensus, incentive, dividends, rank and
emission data for the top-N subnets by parabolic score.

Design choices:
- Only fetch subnets with parabolic_score >= MIN_PARABOLIC_SCORE to conserve
  API credits (129 subnets × 2 pages = 258 calls per epoch; top-30 = 60 calls).
- Upsert on (netuid, uid, block_number) — safe to re-run.
- Emission field from API is in RAO (integer string) — divide by 1e9 for TAO.
- daily_validating_tao is also RAO — divide by 1e9.

Rate budget: ~60 API calls at 5 req/min = ~12 min for top 30 subnets.
"""

from __future__ import annotations

import logging
import statistics
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from src.api_clients.taostats import TaoStatsClient
from src.db.models import MetagraphSnapshot

log = logging.getLogger(__name__)

MIN_PARABOLIC_SCORE = 45   # Only ingest metagraph for subnets scoring above this
MAX_SUBNETS         = 40   # Cap to control API call budget per epoch
RAO_DIVISOR         = 1e9


def _safe_float(val: Any) -> float | None:
    if val is None:
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def _rao_to_tao(val: Any) -> float | None:
    f = _safe_float(val)
    return f / RAO_DIVISOR if f is not None else None


def _hotkey(val: Any) -> str | None:
    if isinstance(val, dict):
        return val.get("ss58") or val.get("hex")
    return str(val) if val else None


def ingest_metagraph(
    session: Session,
    ts_client: TaoStatsClient,
    current_block: int,
    active_netuids: list[int] | None = None,
) -> dict[int, dict]:
    """
    Fetch and store metagraph data for the top subnets.

    Returns per-subnet aggregates:
      {netuid: {vtrust_avg, vtrust_median, validator_count, miner_count}}

    These aggregates are consumed by the scoring engine to update subnet_scores.
    """
    now = datetime.now(timezone.utc)

    # ── 1. Identify which subnets to fetch ───────────────────────────────────
    score_sql = text("""
        SELECT DISTINCT ON (netuid) netuid, parabolic_score
        FROM subnet_scores
        WHERE netuid != 0
        ORDER BY netuid, scored_at DESC
    """)
    all_scores = {
        row.netuid: float(row.parabolic_score or 0)
        for row in session.execute(score_sql).fetchall()
    }

    # Filter to active netuids if provided, otherwise use all
    if active_netuids:
        candidate_netuids = [n for n in active_netuids if n != 0]
    else:
        candidate_netuids = list(all_scores.keys())

    # Sort by parabolic score, take top N above threshold
    eligible = sorted(
        [n for n in candidate_netuids if all_scores.get(n, 0) >= MIN_PARABOLIC_SCORE],
        key=lambda n: all_scores.get(n, 0),
        reverse=True,
    )[:MAX_SUBNETS]

    if not eligible:
        log.info("No subnets above metagraph threshold — skipping")
        return {}

    log.info("Fetching metagraph for %d subnets (score ≥ %d)", len(eligible), MIN_PARABOLIC_SCORE)

    aggregates: dict[int, dict] = {}
    total_rows = 0

    # ── 2. Fetch + store per subnet ──────────────────────────────────────────
    # All API calls MUST complete before the DB session opens (prevents lock storms)
    raw_by_netuid: dict[int, list[dict]] = {}
    for netuid in eligible:
        try:
            rows = ts_client.get_metagraph(netuid)
            raw_by_netuid[netuid] = rows
            log.debug("  netuid=%d  neurons=%d", netuid, len(rows))
        except Exception as exc:
            log.warning("Metagraph fetch failed for netuid=%d: %s", netuid, exc)
            raw_by_netuid[netuid] = []

    # ── 3. Write to DB + compute aggregates ──────────────────────────────────
    for netuid, rows in raw_by_netuid.items():
        if not rows:
            continue

        validator_vtrusts: list[float] = []
        validator_count = 0
        miner_count = 0

        records = []
        for row in rows:
            uid = row.get("uid")
            if uid is None:
                continue

            hotkey_val = _hotkey(row.get("hotkey"))
            vtrust = _safe_float(row.get("validator_trust"))
            trust  = _safe_float(row.get("trust"))
            consensus_val = _safe_float(row.get("consensus"))
            incentive_val = _safe_float(row.get("incentive"))
            dividends_val = _safe_float(row.get("dividends"))
            rank_val      = row.get("rank")
            active_val    = row.get("active")
            vp            = row.get("validator_permit")
            immune_val    = row.get("is_immunity_period") or row.get("is_immune")
            emission_tao  = _rao_to_tao(row.get("emission"))
            dvt           = _rao_to_tao(row.get("daily_validating_tao"))

            records.append({
                "netuid":               netuid,
                "uid":                  uid,
                "hotkey":               hotkey_val,
                "block_number":         current_block,
                "vtrust":               vtrust,
                "trust":                trust,
                "consensus":            consensus_val,
                "incentive":            incentive_val,
                "dividends":            dividends_val,
                "rank":                 rank_val,
                "active":               active_val,
                "validator_permit":     vp,
                "is_immune":            immune_val,
                "emission_tao":         emission_tao,
                "daily_validating_tao": dvt,
                "fetched_at":           now,
            })

            # Aggregate vtrust for validators only
            if vp and active_val:
                validator_count += 1
                if vtrust is not None:
                    validator_vtrusts.append(vtrust)
            elif active_val and not vp:
                miner_count += 1

        # Bulk upsert
        for rec in records:
            stmt = (
                pg_insert(MetagraphSnapshot)
                .values(**rec)
                .on_conflict_do_update(
                    constraint="uq_meta_netuid_uid_block",
                    set_={k: rec[k] for k in rec if k not in ("netuid", "uid", "block_number")},
                )
            )
            session.execute(stmt)
        total_rows += len(records)

        # Build aggregates for scoring engine
        if validator_vtrusts:
            aggregates[netuid] = {
                "vtrust_avg":    round(sum(validator_vtrusts) / len(validator_vtrusts), 6),
                "vtrust_median": round(statistics.median(validator_vtrusts), 6),
                "validator_count": validator_count,
                "miner_count":     miner_count,
            }
        else:
            aggregates[netuid] = {
                "vtrust_avg":    None,
                "vtrust_median": None,
                "validator_count": validator_count,
                "miner_count":     miner_count,
            }

    session.flush()
    log.info(
        "Metagraph ingest complete: %d subnets, %d neuron rows, %d with vtrust data",
        len(eligible), total_rows, len(aggregates),
    )
    return aggregates
