"""
Historical backfill script — ingests all data from dTAO launch (Feb 14 2025)
to the present, one daily chunk at a time.

Usage:
    # Full backfill from dTAO launch to today
    python -m src.pipeline.backfill

    # Resume from a specific date (if a previous run was interrupted)
    python -m src.pipeline.backfill --from-date 2025-06-01

    # Backfill a specific date range only
    python -m src.pipeline.backfill --from-date 2025-03-01 --to-date 2025-04-01

    # Dry run (fetch but do not write to DB)
    python -m src.pipeline.backfill --dry-run

Strategy:
  - Pull data in daily chunks (one chunk = one calendar day).
  - Uses TAOSTATS_API_KEY_BACKFILL env var so the live pipeline key is untouched.
  - Each chunk is wrapped in a PipelineRun record so gaps/failures are visible.
  - Already-stored blocks are skipped via ON CONFLICT DO NOTHING.
  - Progress is printed with tqdm and logged to the pipeline_runs table.

Rate limit note:
  Free tier = 5 req/min (~10k calls/month).  With ~14 months of daily chunks
  and 3 endpoints per chunk, expect ~24-48 hours for a full backfill.
  Run in a screen/tmux session so it survives terminal close.
"""

from __future__ import annotations

import argparse
import logging
import sys
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import text
from tqdm import tqdm

from src.api_clients.taostats import TaoStatsClient
from src.config import settings
from src.db.connection import create_all_tables, get_session
from src.db.models import PipelineRun
from src.pipeline.ingestion import (
    ingest_pool_snapshots,
    ingest_subnet_emissions,
    ingest_validator_weights,
    upsert_subnets,
)

log = logging.getLogger(__name__)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
    stream=sys.stdout,
)

# dTAO launch block on Bittensor Finney (~Feb 14 2025).
# Bittensor produces ~7200 blocks/day (12-second block time).
_DTAO_LAUNCH_DATE = date(2025, 2, 14)
_DTAO_LAUNCH_BLOCK = 4_920_000


def _date_to_approx_block(d: date) -> int:
    days_since_launch = (d - _DTAO_LAUNCH_DATE).days
    return _DTAO_LAUNCH_BLOCK + days_since_launch * 7200


def _get_resume_date() -> date | None:
    """
    Query pipeline_runs for the last successfully completed backfill day
    and return the next day to process. Returns None if no backfill has run yet.
    """
    try:
        with get_session() as session:
            result = session.execute(
                text(
                    "SELECT MAX(to_block) FROM pipeline_runs "
                    "WHERE run_type = 'backfill' AND status = 'success'"
                )
            ).scalar()
        if result:
            days = (int(result) - _DTAO_LAUNCH_BLOCK) / 7200
            last_completed = _DTAO_LAUNCH_DATE + timedelta(days=round(days))
            return last_completed + timedelta(days=1)
    except Exception as exc:
        log.warning("Could not determine resume date: %s", exc)
    return None


def date_range(start: date, end: date):
    current = start
    while current <= end:
        yield current
        current += timedelta(days=1)


def backfill_day(
    client: TaoStatsClient,
    target_date: date,
    dry_run: bool = False,
) -> dict[str, int]:
    counts: dict[str, int] = {}
    started = datetime.now(timezone.utc)
    run_record_id: int | None = None

    if not dry_run:
        with get_session() as session:
            run = PipelineRun(
                run_type="backfill",
                status="running",
                started_at=started,
            )
            session.add(run)
            session.flush()
            run_record_id = run.id

    try:
        from_block = _date_to_approx_block(target_date)
        to_block = _date_to_approx_block(target_date + timedelta(days=1)) - 1

        # ── 1. Pool history ───────────────────────────────────────────────────
        # Cap at 1 page (200 rows) per day — enough for trend calculations
        # without burning API budget (early days have 100+ pages of history).
        try:
            pool_rows = client.get_pool_history(
                from_date=target_date, to_date=target_date, max_pages=1
            )
        except Exception as exc:
            log.warning("Pool history failed for %s: %s", target_date, exc)
            pool_rows = []

        if not dry_run and pool_rows:
            with get_session() as session:
                # Pass full rows so names are preserved, not dummy netuid-only dicts
                upsert_subnets(session, pool_rows)
                counts["pool_snapshots"] = ingest_pool_snapshots(session, pool_rows)

        # ── 2. Subnet emissions ───────────────────────────────────────────────
        # Cap at 1 page (200 rows) — covers all 129 subnets for a given day.
        # Full pagination burns ~7 API calls/day × 411 days = 2,877 extra calls.
        try:
            emission_rows = client.get_subnet_emissions(
                from_block=from_block,
                to_block=to_block,
                max_pages=1,
            )
        except Exception as exc:
            log.warning("Subnet emissions failed for %s: %s", target_date, exc)
            emission_rows = []

        if not dry_run and emission_rows:
            with get_session() as session:
                counts["subnet_emissions"] = ingest_subnet_emissions(session, emission_rows)

        # ── 3. Validator weights — skipped for backfill ───────────────────────
        # Historical weight vectors are only needed for Phase 3 (overlap
        # detector). Live pipeline collects current weights every epoch.
        # Re-enable when Phase 3 backfill is needed.

        if not dry_run and run_record_id is not None:
            total = sum(counts.values())
            with get_session() as session:
                run_obj = session.get(PipelineRun, run_record_id)
                if run_obj:
                    run_obj.status = "success"
                    run_obj.rows_inserted = total
                    run_obj.from_block = from_block
                    run_obj.to_block = to_block
                    run_obj.finished_at = datetime.now(timezone.utc)

    except Exception as exc:
        log.error("Backfill failed for %s: %s", target_date, exc)
        if not dry_run and run_record_id is not None:
            with get_session() as session:
                run_obj = session.get(PipelineRun, run_record_id)
                if run_obj:
                    run_obj.status = "failed"
                    run_obj.error_message = str(exc)[:2000]
                    run_obj.finished_at = datetime.now(timezone.utc)
        raise

    return counts


def run_backfill(from_date: date, to_date: date, dry_run: bool = False) -> None:
    total_days = (to_date - from_date).days + 1
    log.info(
        "Starting backfill: %s → %s  (%d days)  dry_run=%s",
        from_date, to_date, total_days, dry_run,
    )

    if not dry_run:
        create_all_tables()

    # Use the dedicated backfill key if available, otherwise fall back to main key
    backfill_key = settings.taostats_api_key_backfill or settings.taostats_api_key
    log.info(
        "Using %s key",
        "backfill" if settings.taostats_api_key_backfill else "primary (no backfill key set)",
    )

    grand_total: dict[str, int] = {}

    with TaoStatsClient(api_key=backfill_key) as client:
        for target_date in tqdm(
            date_range(from_date, to_date),
            total=total_days,
            desc="Backfill",
            unit="day",
        ):
            try:
                counts = backfill_day(client, target_date, dry_run=dry_run)
                for k, v in counts.items():
                    grand_total[k] = grand_total.get(k, 0) + v
                log.info("%s: %s", target_date, counts)
            except Exception as exc:
                log.warning("Skipping %s due to error: %s", target_date, exc)
                continue

    log.info("Backfill complete. Grand totals: %s", grand_total)


def main() -> None:
    parser = argparse.ArgumentParser(description="TAO Fund historical backfill")
    parser.add_argument(
        "--from-date",
        type=date.fromisoformat,
        default=None,
        help="Start date (ISO format). Omit to auto-resume from last completed date.",
    )
    parser.add_argument(
        "--to-date",
        type=date.fromisoformat,
        default=date.today(),
        help="End date (ISO format, default: today)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Fetch data but do not write to database",
    )
    args = parser.parse_args()

    if args.from_date is None:
        resume = _get_resume_date()
        if resume:
            log.info("Auto-resuming from %s (last completed backfill + 1 day)", resume)
            args.from_date = resume
        else:
            log.info("No previous backfill found. Starting from dTAO launch: %s", settings.dtao_launch_date)
            args.from_date = settings.dtao_launch_date

    if args.from_date > args.to_date:
        print("Backfill already up to date.")
        sys.exit(0)

    run_backfill(
        from_date=args.from_date,
        to_date=args.to_date,
        dry_run=args.dry_run,
    )


if __name__ == "__main__":
    main()
