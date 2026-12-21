"""
Substrate RPC historical pool backfill.

Queries the Bittensor Finney node directly to backfill tao_reserve and
alpha_reserve for every subnet at daily snapshots going back to the dTAO
launch block (Feb 14 2025, block ~4,920,000).

Why this exists:
  The TaoStats pool/history API endpoint ignores date filters — it always
  returns the current block regardless of start_date/end_date. So the only
  way to get historical pool state is by querying the chain directly.

Strategy:
  - One snapshot per day = one block every 7,200 blocks
  - query_map batches ALL subnets in a single RPC call per storage item
  - Each day costs 3 RPC calls: get_block_hash + query SubnetTAO + query SubnetAlphaIn
  - With 415 days of history → ~1,245 RPC calls total (~20-40 min at public node speed)
  - Fully resumable: skips blocks already in subnet_pool_snapshots

Usage:
    # Full backfill from dTAO launch to today
    python -m src.pipeline.pool_backfill_rpc

    # Resume from a specific block
    python -m src.pipeline.pool_backfill_rpc --from-block 5100000

    # Dry run (fetch but do not write to DB)
    python -m src.pipeline.pool_backfill_rpc --dry-run

    # Use a different RPC endpoint
    python -m src.pipeline.pool_backfill_rpc --endpoint wss://my-node:9944
"""

from __future__ import annotations

import argparse
import logging
import sys
import time
from datetime import datetime, timezone

from sqlalchemy import text
from tqdm import tqdm

from src.api_clients.substrate_rpc import SubstrateRPCClient
from src.db.connection import create_all_tables, get_session
from src.pipeline.ingestion import ingest_pool_snapshots

log = logging.getLogger(__name__)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
    stream=sys.stdout,
)

# ── Constants ──────────────────────────────────────────────────────────────────

_DTAO_LAUNCH_BLOCK = 4_920_000
_BLOCKS_PER_DAY    = 7_200       # Bittensor 12-second block time
_SNAPSHOT_INTERVAL = _BLOCKS_PER_DAY   # one snapshot per calendar day
_RAO_PER_TAO       = 1_000_000_000

# Brief pause between block queries — OnFinality free tier allows 500k calls/day,
# we make ~430 total so this is minimal. Small sleep avoids WebSocket timeouts.
_INTER_BLOCK_SLEEP = 0.1  # seconds


# ── Resume logic ───────────────────────────────────────────────────────────────

# The launch block is not a multiple of 7200, so all backfill blocks share
# the same remainder: 4_920_000 % 7_200 = 2_400.
_LAUNCH_REMAINDER = _DTAO_LAUNCH_BLOCK % _SNAPSHOT_INTERVAL  # = 2400


def _get_last_rpc_block() -> int | None:
    """
    Find the highest block_number already stored in subnet_pool_snapshots
    that was sourced from the RPC backfill (i.e. has a block_number that
    aligns to our daily snapshot grid).

    Returns the block number, or None if no RPC snapshots exist yet.
    """
    try:
        with get_session() as session:
            result = session.execute(
                text(
                    "SELECT MAX(block_number) FROM subnet_pool_snapshots "
                    "WHERE block_number >= :launch AND block_number % :interval = :remainder"
                ),
                {
                    "launch":    _DTAO_LAUNCH_BLOCK,
                    "interval":  _SNAPSHOT_INTERVAL,
                    "remainder": _LAUNCH_REMAINDER,
                },
            ).scalar()
        return int(result) if result else None
    except Exception as exc:
        log.warning("Could not query last RPC block: %s", exc)
        return None


def _get_already_fetched_blocks(from_block: int, to_block: int) -> set[int]:
    """
    Return the set of block_numbers in our snapshot grid that already have
    at least one row in subnet_pool_snapshots (for any netuid).
    Used to skip blocks we've already processed.
    """
    try:
        with get_session() as session:
            rows = session.execute(
                text(
                    "SELECT DISTINCT block_number FROM subnet_pool_snapshots "
                    "WHERE block_number >= :from_b AND block_number <= :to_b "
                    "AND block_number % :interval = :remainder"
                ),
                {
                    "from_b":    from_block,
                    "to_b":      to_block,
                    "interval":  _SNAPSHOT_INTERVAL,
                    "remainder": _LAUNCH_REMAINDER,
                },
            ).fetchall()
        return {int(r[0]) for r in rows}
    except Exception as exc:
        log.warning("Could not fetch already-processed blocks: %s", exc)
        return set()


# ── Per-block processing ───────────────────────────────────────────────────────

def _states_to_rows(
    block_number: int,
    states: dict[int, dict[str, int]],
) -> list[dict]:
    """
    Convert raw RPC pool states into the row format expected by ingest_pool_snapshots.

    We pass the TaoStats field names that ingest_pool_snapshots already knows,
    so we can reuse the existing ingestion function unchanged.
    """
    rows = []
    for netuid, s in states.items():
        tao_rao   = s["tao_reserve_rao"]
        alpha_rao = s["alpha_reserve_rao"]

        # Price = TAO per 1 alpha (constant-product AMM)
        # Guard against zero alpha (subnet 0 / root has no alpha pool)
        if alpha_rao and alpha_rao > 0:
            price = tao_rao / alpha_rao  # already a ratio, not RAO
        else:
            price = None

        rows.append({
            "netuid":        netuid,
            "block_number":  block_number,
            # Use the confirmed TaoStats field names so ingest_pool_snapshots
            # maps them correctly (total_tao → tao_reserve, alpha_in_pool → alpha_reserve)
            "total_tao":     tao_rao,    # RAO — ingest_pool_snapshots divides by 1e9
            "alpha_in_pool": alpha_rao,  # RAO
            "price":         price,      # dimensionless ratio (TAO/alpha), no conversion
            # Fields we don't have from RPC — ingest handles None gracefully
            "market_cap":    None,
            "liquidity":     None,
            "root_prop":     None,
        })
    return rows


def backfill_block(
    client: SubstrateRPCClient,
    block_number: int,
    dry_run: bool = False,
) -> int:
    """
    Fetch pool state at block_number and write to DB.
    Returns number of subnet rows written (0 on failure or dry_run).
    """
    states = client.get_pool_states_at(block_number)
    if states is None:
        log.warning("No pool states returned for block %d — skipping", block_number)
        return 0

    rows = _states_to_rows(block_number, states)
    if not rows:
        log.warning("Empty rows for block %d — skipping", block_number)
        return 0

    if dry_run:
        log.info(
            "[dry-run] block %d: %d subnets fetched (not written)",
            block_number, len(rows),
        )
        return 0

    with get_session() as session:
        count = ingest_pool_snapshots(session, rows)

    log.debug("block %d: wrote %d rows", block_number, count)
    return count


# ── Main backfill loop ─────────────────────────────────────────────────────────

def run_rpc_backfill(
    from_block: int,
    to_block: int,
    endpoint: str,
    dry_run: bool = False,
    skip_existing: bool = True,
) -> None:
    """
    Iterate from from_block to to_block in steps of _SNAPSHOT_INTERVAL,
    querying the Substrate node for each block's pool state.
    """
    # Build list of blocks to process
    blocks_to_fetch = list(range(from_block, to_block + 1, _SNAPSHOT_INTERVAL))
    total = len(blocks_to_fetch)

    log.info(
        "RPC pool backfill: blocks %d → %d (%d snapshots, interval=%d)  dry_run=%s",
        from_block, to_block, total, _SNAPSHOT_INTERVAL, dry_run,
    )

    if not dry_run:
        create_all_tables()

    # Skip blocks already in DB
    already_done: set[int] = set()
    if skip_existing and not dry_run:
        log.info("Checking which blocks are already in the database …")
        already_done = _get_already_fetched_blocks(from_block, to_block)
        if already_done:
            log.info("Skipping %d already-fetched blocks", len(already_done))

    remaining = [b for b in blocks_to_fetch if b not in already_done]
    log.info("%d blocks to fetch", len(remaining))

    if not remaining:
        log.info("All blocks already fetched — nothing to do.")
        return

    grand_total_rows = 0

    with SubstrateRPCClient(endpoint=endpoint) as client:
        for block_number in tqdm(remaining, desc="RPC backfill", unit="block"):
            try:
                n = backfill_block(client, block_number, dry_run=dry_run)
                grand_total_rows += n
            except Exception as exc:
                log.warning("Block %d failed: %s — skipping", block_number, exc)

            time.sleep(_INTER_BLOCK_SLEEP)

    log.info(
        "RPC backfill complete. %d blocks processed, %d subnet rows written.",
        len(remaining), grand_total_rows,
    )


# ── CLI entry point ────────────────────────────────────────────────────────────

def main() -> None:
    from src.api_clients.substrate_rpc import _DEFAULT_ENDPOINT  # noqa: PLC0415

    parser = argparse.ArgumentParser(
        description="Substrate RPC historical pool backfill"
    )
    parser.add_argument(
        "--from-block",
        type=int,
        default=None,
        help=(
            "Start block (default: auto-resume from last stored RPC block, "
            "or dTAO launch block if none found)"
        ),
    )
    parser.add_argument(
        "--to-block",
        type=int,
        default=None,
        help="End block (default: latest block in DB or dTAO launch + 1 year)",
    )
    parser.add_argument(
        "--endpoint",
        default=_DEFAULT_ENDPOINT,
        help=f"Substrate WebSocket endpoint (default: {_DEFAULT_ENDPOINT})",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Fetch but do not write to database",
    )
    parser.add_argument(
        "--no-skip",
        action="store_true",
        help="Re-fetch blocks even if already in DB (useful for gap-filling)",
    )
    args = parser.parse_args()

    # Resolve from_block
    if args.from_block is None:
        last = _get_last_rpc_block()
        if last is not None:
            args.from_block = last + _SNAPSHOT_INTERVAL
            log.info("Auto-resuming from block %d (last stored: %d)", args.from_block, last)
        else:
            args.from_block = _DTAO_LAUNCH_BLOCK
            log.info("No previous RPC data found. Starting from dTAO launch block: %d", _DTAO_LAUNCH_BLOCK)

    # Resolve to_block
    if args.to_block is None:
        # Default: approximate current block based on days since launch
        from datetime import date  # noqa: PLC0415
        days_elapsed = (date.today() - date(2025, 2, 14)).days
        args.to_block = _DTAO_LAUNCH_BLOCK + days_elapsed * _BLOCKS_PER_DAY
        log.info("to_block defaulting to approximate current block: %d", args.to_block)

    if args.from_block > args.to_block:
        log.info("from_block (%d) > to_block (%d) — nothing to do.", args.from_block, args.to_block)
        sys.exit(0)

    run_rpc_backfill(
        from_block=args.from_block,
        to_block=args.to_block,
        endpoint=args.endpoint,
        dry_run=args.dry_run,
        skip_existing=not args.no_skip,
    )


if __name__ == "__main__":
    main()
