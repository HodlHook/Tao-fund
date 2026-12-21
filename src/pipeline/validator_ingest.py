"""
Phase 3A — Validator subnet position ingestion.

Strategy: query per-SUBNET (not per-validator).

WHY THE OLD APPROACH FAILED:
  stake_balance/latest/v1?hotkey=X returns (coldkey→hotkey) delegation rows.
  Top validators have 40k+ delegators — the first 800 rows (4 pages) are all
  root-network coldkeys; subnet positions never surface. Result: 0 indexed
  positions for the most important validators (alpha_rank 1-5).

NEW APPROACH:
  1. Fetch top N validators → build tracked hotkey set + metadata.
  2. For each active subnet, call stake_balance/latest/v1?netuid=X (1-2 pages).
     Rows are sorted by balance descending — top validators appear on page 1
     regardless of how many delegators they have.
  3. Filter rows to tracked hotkeys, aggregate stake per (hotkey, netuid).

API cost: ~120 active subnets × 1 page × 12s = ~24 min (same as before,
but now captures tao.bot, Taostats, TAO.com etc correctly).

CRITICAL: All API calls are made BEFORE opening any DB session.
Never hold a DB session open while sleeping for rate-limit retries.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone

from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from src.api_clients.taostats import TaoStatsClient
from src.db.models import ValidatorStakeSnapshot
from src.pipeline.ingestion import upsert_validators

log = logging.getLogger(__name__)

TOP_N_VALIDATORS = 30       # How many top-ranked validators to track
_RAO_PER_TAO = 1_000_000_000


def _tao(rao_str) -> float | None:
    if rao_str is None:
        return None
    try:
        return int(rao_str) / _RAO_PER_TAO
    except (ValueError, TypeError):
        return None


def _extract_ss58(hotkey_field) -> str | None:
    """TaoStats returns hotkey as either a plain string or a dict with 'ss58'."""
    if hotkey_field is None:
        return None
    if isinstance(hotkey_field, dict):
        return hotkey_field.get("ss58")
    return str(hotkey_field)


def _collect_positions_by_subnet(
    client: TaoStatsClient,
    validator_rows: list[dict],
    active_netuids: list[int],
) -> dict[str, dict[int, dict]]:
    """
    API-only phase: for each active subnet, fetch top stakers and filter
    to our tracked validators.

    Returns:
      positions: {hotkey -> {netuid -> {"balance_tao": float, "balance_alpha": float}}}
    """
    # Build tracked hotkey set from validator list
    tracked: dict[str, int] = {}   # hotkey_ss58 → alpha_rank
    for v in validator_rows:
        hk = _extract_ss58(v.get("hotkey"))
        if hk:
            tracked[hk] = int(v.get("alpha_rank") or 999)

    log.info(
        "Per-subnet scan: %d tracked validators across %d subnets",
        len(tracked), len(active_netuids),
    )

    positions: dict[str, dict[int, dict]] = {}

    for i, netuid in enumerate(active_netuids):
        log.debug("[%d/%d] Fetching stakers for netuid=%d", i + 1, len(active_netuids), netuid)
        try:
            # 1 page = 200 rows, sufficient to catch top validators (sorted by
            # balance descending). Using 2 pages doubled API calls with minimal gain.
            stake_rows = client.get_coldkey_stakes(netuid=netuid, max_pages=1)
        except Exception as exc:
            log.warning("Failed to fetch stakers for netuid=%d: %s", netuid, exc)
            continue

        for sr in stake_rows:
            hotkey = _extract_ss58(sr.get("hotkey"))
            if not hotkey or hotkey not in tracked:
                continue

            balance_tao = _tao(sr.get("balance_as_tao")) or 0.0
            balance_alpha = _tao(sr.get("balance")) or 0.0

            if hotkey not in positions:
                positions[hotkey] = {}
            if netuid not in positions[hotkey]:
                positions[hotkey][netuid] = {"balance_tao": 0.0, "balance_alpha": 0.0}

            positions[hotkey][netuid]["balance_tao"] += balance_tao
            positions[hotkey][netuid]["balance_alpha"] += balance_alpha

    total_subnet_positions = sum(len(v) for v in positions.values())
    log.info(
        "Per-subnet scan complete: %d validators with positions, %d total (hotkey, netuid) pairs",
        len(positions), total_subnet_positions,
    )
    return positions


def ingest_validator_subnet_positions(
    session: Session,
    client: TaoStatsClient,
    current_block: int,
    top_n: int = TOP_N_VALIDATORS,
    active_netuids: list[int] | None = None,
) -> int:
    """
    Fetch top validators + their per-subnet stakes via per-subnet queries,
    then write to DB in one batch.

    active_netuids: list of netuids to scan (from pool_rows in orchestrator).
    If None, falls back to querying all netuids from validator list (less accurate).

    API calls are completed BEFORE any session write to prevent
    long-held DB locks during rate-limit sleep intervals.
    """
    # ── Phase 1: ALL API calls first (no DB session open) ─────────────────────
    log.info("Fetching top %d validators...", top_n)
    validator_rows = client.get_top_validators(limit=top_n)
    if not validator_rows:
        log.warning("No validators returned from TaoStats")
        return 0

    if not active_netuids:
        log.warning("No active_netuids provided — skipping per-subnet scan")
        return 0

    # Filter out netuid=0 (root network — not an alpha subnet)
    netuids_to_scan = [n for n in active_netuids if n != 0]

    positions = _collect_positions_by_subnet(client, validator_rows, netuids_to_scan)
    if not positions:
        log.warning("No validator positions found in subnet scan")
        return 0

    # ── Phase 2: single DB write batch ────────────────────────────────────────
    now = datetime.now(timezone.utc)

    # Upsert validator reference rows (updates alpha_rank, dominance, etc.)
    upsert_validators(session, validator_rows)

    # Build per-validator alpha_rank lookup
    rank_by_hotkey: dict[str, int] = {}
    for v in validator_rows:
        hk = _extract_ss58(v.get("hotkey"))
        if hk:
            rank_by_hotkey[hk] = int(v.get("alpha_rank") or 999)

    rows_inserted = 0
    for hotkey, netuid_totals in positions.items():
        alpha_rank = rank_by_hotkey.get(hotkey, 999)
        for netuid, agg in netuid_totals.items():
            stmt = (
                pg_insert(ValidatorStakeSnapshot)
                .values(
                    validator_hotkey=hotkey,
                    netuid=netuid,
                    block_number=current_block,
                    epoch_number=None,
                    stake_tao=agg["balance_tao"],
                    delegated_stake_tao=agg["balance_tao"],
                    self_stake_tao=None,
                    rank=alpha_rank,
                    trust=None,
                    is_active=True,
                    fetched_at=now,
                )
                .on_conflict_do_nothing(constraint="uq_vs_hotkey_netuid_block")
            )
            session.execute(stmt)
            rows_inserted += 1

    total_subnets_covered = sum(len(v) for v in positions.values())
    log.info(
        "Validator subnet positions: %d validators, %d subnet positions, %d rows inserted",
        len(positions), total_subnets_covered, rows_inserted,
    )
    return rows_inserted
