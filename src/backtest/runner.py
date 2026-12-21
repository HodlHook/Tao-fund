"""
Backtest runner — score all subnets at weekly checkpoints across dTAO history.

Calls score_all_subnets(as_of_block=X) at each checkpoint so the scoring engine
only sees data that existed at that point in time (no look-ahead bias).
Writes results to subnet_scores using the same schema as the live pipeline.

Design choices:
  - Weekly steps (50,400 blocks) → ~59 checkpoints over 415 days.
    Daily would be ~415 queries, each touching millions of rows — slow and unnecessary
    for backtesting. Weekly gives enough resolution to measure 30d/60d returns.
  - First meaningful checkpoint is 30 days after dTAO launch (flow scores need history).
  - Fully idempotent: uq_ss_netuid_block prevents double-writes, so re-runs are safe.
  - Also works for partial history: if backfill is still running, scores whatever is in DB.

Usage:
  # Score all available history
  python -m src.backtest.runner

  # Score a specific date range
  python -m src.backtest.runner --from-date 2025-03-15 --to-date 2025-12-31

  # Dry run: print checkpoints but don't write
  python -m src.backtest.runner --dry-run

  # Weekly scoring (default) or daily (slower, higher resolution)
  python -m src.backtest.runner --step-days 1
"""

from __future__ import annotations

import argparse
import logging
import sys
from datetime import date, timedelta

from src.config import settings
from src.db.connection import get_session
from src.scoring_engine import score_all_subnets

log = logging.getLogger(__name__)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
    stream=sys.stdout,
)

# ── Constants ──────────────────────────────────────────────────────────────────

_DTAO_LAUNCH_DATE  = date(2025, 2, 14)
_DTAO_LAUNCH_BLOCK = 4_920_000
_BLOCKS_PER_DAY    = 7_200

# Don't score until we have 30 days of pool history — flow scores are meaningless before that
_WARMUP_DAYS = 30


def _date_to_block(d: date) -> int:
    """Convert a calendar date to its approximate block number."""
    delta = (d - _DTAO_LAUNCH_DATE).days
    return _DTAO_LAUNCH_BLOCK + delta * _BLOCKS_PER_DAY


def _block_already_scored(block: int) -> bool:
    """Return True if subnet_scores already has rows at this block."""
    try:
        from sqlalchemy import text  # noqa: PLC0415
        with get_session() as session:
            count = session.execute(
                text("SELECT COUNT(*) FROM subnet_scores WHERE block_number = :b"),
                {"b": block},
            ).scalar()
        return int(count or 0) > 0
    except Exception as exc:
        log.warning("Could not check existing scores: %s", exc)
        return False


def _has_pool_data_at(block: int) -> bool:
    """Return True if we have at least some pool snapshots at or before this block."""
    try:
        from sqlalchemy import text  # noqa: PLC0415
        with get_session() as session:
            count = session.execute(
                text("SELECT COUNT(*) FROM subnet_pool_snapshots WHERE block_number <= :b"),
                {"b": block},
            ).scalar()
        return int(count or 0) > 10  # at least a few subnets
    except Exception as exc:
        log.warning("Could not check pool data: %s", exc)
        return False


def run_backtest(
    from_date: date,
    to_date: date,
    step_days: int = 7,
    dry_run: bool = False,
    skip_existing: bool = True,
) -> None:
    """
    Score all subnets at every step_days checkpoint between from_date and to_date.
    """
    total_days = (to_date - from_date).days
    checkpoints = list(range(0, total_days + 1, step_days))

    log.info(
        "Backtest run: %s → %s  step=%d days  checkpoints=%d  dry_run=%s",
        from_date, to_date, step_days, len(checkpoints), dry_run,
    )

    scored    = 0
    skipped   = 0
    no_data   = 0

    for i, day_offset in enumerate(checkpoints):
        checkpoint_date  = from_date + timedelta(days=day_offset)
        block            = _date_to_block(checkpoint_date)

        if skip_existing and not dry_run and _block_already_scored(block):
            skipped += 1
            log.debug("  [%s] block %d — already scored, skipping", checkpoint_date, block)
            continue

        if not _has_pool_data_at(block):
            no_data += 1
            log.warning(
                "  [%s] block %d — no pool data available yet, skipping",
                checkpoint_date, block,
            )
            continue

        log.info(
            "  [%s] checkpoint %d/%d  block %d",
            checkpoint_date, i + 1, len(checkpoints), block,
        )

        if dry_run:
            log.info("  [dry-run] would score block %d", block)
            scored += 1
            continue

        try:
            with get_session() as session:
                n = score_all_subnets(session, as_of_block=block)
            log.info("    → %d subnets scored", n)
            scored += 1
        except Exception as exc:
            log.error("    Scoring failed at block %d: %s", block, exc)

    log.info(
        "Backtest complete.  scored=%d  skipped=%d  no_data=%d",
        scored, skipped, no_data,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Run historical backtest scoring")
    parser.add_argument(
        "--from-date",
        default=None,
        help=(
            f"Start date YYYY-MM-DD "
            f"(default: dTAO launch + {_WARMUP_DAYS}d warmup = "
            f"{_DTAO_LAUNCH_DATE + timedelta(days=_WARMUP_DAYS)})"
        ),
    )
    parser.add_argument(
        "--to-date",
        default=None,
        help="End date YYYY-MM-DD (default: yesterday)",
    )
    parser.add_argument(
        "--step-days",
        type=int,
        default=7,
        help="Days between scoring checkpoints (default: 7)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print checkpoints but do not write to DB",
    )
    parser.add_argument(
        "--no-skip",
        action="store_true",
        help="Re-score even if already scored (useful after weight changes)",
    )
    args = parser.parse_args()

    from_date = (
        date.fromisoformat(args.from_date)
        if args.from_date
        else _DTAO_LAUNCH_DATE + timedelta(days=_WARMUP_DAYS)
    )
    to_date = (
        date.fromisoformat(args.to_date)
        if args.to_date
        else date.today() - timedelta(days=1)
    )

    if from_date > to_date:
        log.info("from_date (%s) > to_date (%s) — nothing to do.", from_date, to_date)
        sys.exit(0)

    run_backtest(
        from_date=from_date,
        to_date=to_date,
        step_days=args.step_days,
        dry_run=args.dry_run,
        skip_existing=not args.no_skip,
    )


if __name__ == "__main__":
    main()
