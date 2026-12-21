"""
Historical pool backfill via TaoStats subnet_emission endpoint.

WHY THIS EXISTS
  The Substrate RPC approach failed: the public Finney node is a pruned node —
  it discards state for blocks older than ~256 blocks. Block 4,920,000 is gone.
  The TaoStats /pool/history endpoint ignores date filters (always returns current
  block). But /subnet_emission/v1 DOES support block_start/block_end and returns
  tao_in_pool + alpha_in_pool alongside emission data.

STRATEGY
  - Iterate day by day from dTAO launch (block 4,920,000, Feb 14 2025) to today.
  - Each day = one 7,200-block window (12-second blocks × 600 blocks/epoch…
    actually ~7,200 blocks/day at 12s each).
  - For each window, paginate through all emission rows (per-epoch, per-subnet).
  - Keep the LAST row per netuid in that window (highest block = end-of-day state).
  - Normalize field names and call ingest_pool_snapshots to write to DB.
  - Also call ingest_subnet_emissions to write emission data (free, same API call).
  - Fully resumable: skips days that already have pool data in DB.

VOLUME ESTIMATE (as of April 2026)
  ~415 days × ~540 rows/day ÷ 200 rows/page ≈ ~1,100 API pages
  At 5 req/min per key, alternating 2 keys → ~110 min total

USAGE
  # Full backfill from dTAO launch to today
  python -m src.pipeline.emission_pool_backfill

  # Dry run (fetch + print but do not write to DB)
  python -m src.pipeline.emission_pool_backfill --dry-run

  # Resume from a specific date
  python -m src.pipeline.emission_pool_backfill --from-date 2025-06-01

  # Verbose: also print per-day stats
  python -m src.pipeline.emission_pool_backfill --verbose
"""

from __future__ import annotations

import argparse
import logging
import sys
import time
from datetime import date, datetime, timedelta, timezone
from typing import Iterator

import httpx

from src.db.connection import create_all_tables, get_session
from src.pipeline.ingestion import ingest_pool_snapshots, ingest_subnet_emissions
from src.config import settings

log = logging.getLogger(__name__)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
    stream=sys.stdout,
)

# ── Constants ──────────────────────────────────────────────────────────────────

_DTAO_LAUNCH_DATE  = date(2025, 2, 14)
_DTAO_LAUNCH_BLOCK = 4_920_000
_BLOCKS_PER_DAY    = 7_200   # 12-second block time

_BASE_URL  = "https://api.taostats.io"
_ENDPOINT  = "/api/dtao/subnet_emission/v1"
_PAGE_SIZE = 200

# Conservative rate: 5 req/min per key, we alternate 2 keys → effectively 10/min
# Sleep 6s between requests to stay safely under the limit.
_REQUEST_SLEEP = 6.0   # seconds between API calls


# ── API key rotation ───────────────────────────────────────────────────────────

def _get_api_keys() -> list[str]:
    """Return the two API keys from settings (primary + backfill)."""
    keys = []
    if getattr(settings, "taostats_api_key", None):
        keys.append(settings.taostats_api_key)
    if getattr(settings, "taostats_api_key_backfill", None):
        keys.append(settings.taostats_api_key_backfill)
    if not keys:
        raise RuntimeError("No TaoStats API keys found in settings/env")
    return keys


class _KeyRotator:
    def __init__(self, keys: list[str]) -> None:
        self._keys = keys
        self._idx  = 0

    def current(self) -> str:
        return self._keys[self._idx % len(self._keys)]

    def rotate(self) -> None:
        self._idx += 1


# ── Pagination helper ──────────────────────────────────────────────────────────

def _fetch_page(
    client: httpx.Client,
    key: str,
    block_start: int,
    block_end: int,
    page: int,
) -> tuple[list[dict], int]:
    """
    Fetch one page of emission data for the given block range.
    Returns (rows, total_pages).
    Raises on HTTP error or missing data key.
    """
    for attempt in range(1, 4):
        try:
            resp = client.get(
                _BASE_URL + _ENDPOINT,
                params={
                    "block_start": block_start,
                    "block_end":   block_end,
                    "limit":       _PAGE_SIZE,
                    "page":        page,
                },
                headers={"Authorization": key},
                timeout=30.0,
            )
            if resp.status_code == 429:
                retry_after = int(resp.headers.get("Retry-After", 60))
                log.warning("Rate limited. Sleeping %ds …", retry_after)
                time.sleep(retry_after)
                continue
            resp.raise_for_status()
            body = resp.json()
            rows        = body.get("data") or body.get("results") or []
            total_pages = body.get("pagination", {}).get("total_pages", 1)
            return rows, int(total_pages)
        except (httpx.RequestError, httpx.HTTPStatusError) as exc:
            log.warning("Page fetch failed (attempt %d/3): %s", attempt, exc)
            if attempt < 3:
                time.sleep(10)
    return [], 1


def _iter_day(
    client: httpx.Client,
    rotator: _KeyRotator,
    block_start: int,
    block_end: int,
) -> Iterator[dict]:
    """
    Yield all emission rows for [block_start, block_end], paginating fully.
    Rotates API key between pages.
    """
    page = 1
    while True:
        rows, total_pages = _fetch_page(
            client, rotator.current(), block_start, block_end, page
        )
        rotator.rotate()
        time.sleep(_REQUEST_SLEEP)

        yield from rows

        if page >= total_pages or not rows:
            break
        page += 1


# ── DB helpers ─────────────────────────────────────────────────────────────────

def _day_already_fetched(block_start: int, block_end: int) -> bool:
    """Return True if at least one pool snapshot exists in this block range."""
    try:
        from sqlalchemy import text  # noqa: PLC0415
        with get_session() as session:
            count = session.execute(
                text(
                    "SELECT COUNT(*) FROM subnet_pool_snapshots "
                    "WHERE block_number >= :s AND block_number <= :e"
                ),
                {"s": block_start, "e": block_end},
            ).scalar()
        return int(count or 0) > 0
    except Exception as exc:
        log.warning("Could not check existing data: %s", exc)
        return False


# ── Row normalization ──────────────────────────────────────────────────────────

def _normalize_emission_row(r: dict) -> dict:
    """
    Map emission endpoint field names to the format ingest_pool_snapshots expects.

    Emission endpoint fields:
      netuid, block_number, timestamp,
      tao_in_pool  (RAO) → map to total_tao
      alpha_in_pool (RAO) → already named correctly
      alpha_rewards (RAO) → for emission ingestion only

    ingest_pool_snapshots looks for:
      total_tao or tao_in or tao_reserve  → tao_reserve in DB
      alpha_in_pool or total_alpha         → alpha_reserve in DB
      price                                → computed below if missing
    """
    tao_rao   = r.get("tao_in_pool")
    alpha_rao = r.get("alpha_in_pool")

    # Compute price (TAO per 1 alpha) from pool reserves if not provided
    price = None
    if tao_rao and alpha_rao and int(alpha_rao) > 0:
        price = int(tao_rao) / int(alpha_rao)

    return {
        "netuid":        r.get("netuid"),
        "block_number":  r.get("block_number"),
        # Map tao_in_pool → total_tao so ingest_pool_snapshots picks it up
        "total_tao":     tao_rao,
        "alpha_in_pool": alpha_rao,
        "price":         price,
        # Emission fields (for ingest_subnet_emissions)
        "alpha_rewards": r.get("alpha_rewards"),
    }


# ── Main backfill loop ─────────────────────────────────────────────────────────

def run_emission_pool_backfill(
    from_date: date,
    to_date:   date,
    dry_run:   bool = False,
    verbose:   bool = False,
) -> None:
    """
    Iterate day by day from from_date to to_date, fetching pool + emission data
    via the TaoStats subnet_emission endpoint.
    """
    total_days = (to_date - from_date).days + 1
    log.info(
        "Emission pool backfill: %s → %s (%d days)  dry_run=%s",
        from_date, to_date, total_days, dry_run,
    )

    if not dry_run:
        create_all_tables()

    api_keys = _get_api_keys()
    log.info("Using %d API key(s)", len(api_keys))
    rotator = _KeyRotator(api_keys)

    pool_rows_total     = 0
    emission_rows_total = 0
    days_skipped        = 0
    days_fetched        = 0

    with httpx.Client() as client:
        for day_offset in range(total_days):
            current_date = from_date + timedelta(days=day_offset)
            days_elapsed  = (current_date - _DTAO_LAUNCH_DATE).days
            block_start   = _DTAO_LAUNCH_BLOCK + days_elapsed * _BLOCKS_PER_DAY
            block_end     = block_start + _BLOCKS_PER_DAY - 1

            # Skip days already in DB
            if not dry_run and _day_already_fetched(block_start, block_end):
                days_skipped += 1
                if verbose:
                    log.info("  [%s] blocks %d-%d — already in DB, skipping",
                             current_date, block_start, block_end)
                continue

            log.info(
                "[%s] day %d/%d  blocks %d-%d",
                current_date, day_offset + 1, total_days, block_start, block_end,
            )

            # Fetch all emission rows for this day, keep last per netuid
            last_per_netuid: dict[int, dict] = {}
            all_rows: list[dict] = []

            for raw_row in _iter_day(client, rotator, block_start, block_end):
                netuid      = raw_row.get("netuid")
                block_num   = raw_row.get("block_number", 0)
                existing    = last_per_netuid.get(netuid)

                # Keep row with the highest block_number per netuid (end-of-day state)
                if existing is None or int(block_num) > int(existing.get("block_number", 0)):
                    last_per_netuid[netuid] = raw_row

                all_rows.append(raw_row)

            if not last_per_netuid:
                log.warning("  [%s] No data returned — skipping", current_date)
                continue

            # Normalize for ingestion
            pool_rows      = [_normalize_emission_row(r) for r in last_per_netuid.values()]
            emission_rows  = [_normalize_emission_row(r) for r in all_rows]

            if verbose:
                log.info(
                    "  [%s] %d subnets × last-block snapshot  (%d total epochs fetched)",
                    current_date, len(pool_rows), len(all_rows),
                )

            if dry_run:
                log.info(
                    "  [dry-run] %s: would write %d pool rows, %d emission rows",
                    current_date, len(pool_rows), len(all_rows),
                )
                days_fetched += 1
                continue

            # Write pool snapshots (one per netuid per day)
            with get_session() as session:
                p = ingest_pool_snapshots(session, pool_rows)
                pool_rows_total += p

            # Write all emission epochs (full granularity)
            with get_session() as session:
                e = ingest_subnet_emissions(session, emission_rows)
                emission_rows_total += e

            days_fetched += 1

    log.info(
        "Backfill complete. %d days fetched, %d skipped.  "
        "Pool rows: %d  Emission rows: %d",
        days_fetched, days_skipped, pool_rows_total, emission_rows_total,
    )


# ── CLI ────────────────────────────────────────────────────────────────────────

def main() -> None:
    parser = argparse.ArgumentParser(
        description="Backfill historical pool + emission data via TaoStats subnet_emission endpoint"
    )
    parser.add_argument(
        "--from-date",
        default=None,
        help="Start date YYYY-MM-DD (default: dTAO launch = 2025-02-14)",
    )
    parser.add_argument(
        "--to-date",
        default=None,
        help="End date YYYY-MM-DD (default: yesterday)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Fetch but do not write to database",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="Print per-day stats",
    )
    args = parser.parse_args()

    from_date = (
        date.fromisoformat(args.from_date) if args.from_date else _DTAO_LAUNCH_DATE
    )
    to_date = (
        date.fromisoformat(args.to_date)
        if args.to_date
        else date.today() - timedelta(days=1)
    )

    if from_date > to_date:
        log.info("from_date (%s) > to_date (%s) — nothing to do.", from_date, to_date)
        sys.exit(0)

    run_emission_pool_backfill(
        from_date=from_date,
        to_date=to_date,
        dry_run=args.dry_run,
        verbose=args.verbose,
    )


if __name__ == "__main__":
    main()
