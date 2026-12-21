"""
Live polling scheduler — entry point for the `pipeline` Docker service.

Runs an epoch pull every POLL_INTERVAL_SECONDS (default 4320 = ~72 min).
Starts with an immediate pull on launch, then waits for the next interval.

Startup sequence:
  1. Wait for PostgreSQL to be ready.
  2. Create tables (idempotent).
  3. Pull immediately.
  4. Schedule recurring pulls.
"""

from __future__ import annotations

import logging
import signal
import sys
import time

import structlog
from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.interval import IntervalTrigger

from src.config import settings
from src.db.connection import check_connection, create_all_tables
from src.pipeline.orchestrator import EpochPipeline


def configure_logging() -> None:
    logging.basicConfig(
        level=getattr(logging, settings.log_level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
        stream=sys.stdout,
    )
    structlog.configure(
        wrapper_class=structlog.make_filtering_bound_logger(
            getattr(logging, settings.log_level.upper(), logging.INFO)
        ),
    )


def wait_for_db(max_attempts: int = 30, delay: int = 5) -> None:
    log = logging.getLogger(__name__)
    for attempt in range(1, max_attempts + 1):
        if check_connection():
            log.info("Database ready.")
            return
        log.warning("DB not ready (attempt %d/%d), retrying in %ds...", attempt, max_attempts, delay)
        time.sleep(delay)
    log.error("Database never became ready. Exiting.")
    sys.exit(1)


def run_epoch() -> None:
    log = logging.getLogger(__name__)
    log.info("=== Starting epoch pull ===")
    pipeline = EpochPipeline()
    try:
        counts = pipeline.run()
        log.info("=== Epoch pull done: %s ===", counts)
    except Exception as exc:
        log.error("Epoch pull failed (will retry next interval): %s", exc)
    finally:
        pipeline.close()


def main() -> None:
    configure_logging()
    log = logging.getLogger(__name__)

    log.info(
        "TAO Fund Pipeline starting up. Poll interval: %ds (%0.1f min)",
        settings.poll_interval_seconds,
        settings.poll_interval_seconds / 60,
    )

    wait_for_db()
    create_all_tables()
    log.info("Schema ready.")

    # Immediate first pull
    run_epoch()

    # Schedule recurring pulls
    scheduler = BlockingScheduler(timezone="UTC")
    scheduler.add_job(
        run_epoch,
        trigger=IntervalTrigger(seconds=settings.poll_interval_seconds),
        id="epoch_pull",
        name="Epoch data pull",
        max_instances=1,
        coalesce=True,
        misfire_grace_time=300,
    )

    def _shutdown(signum: int, frame: object) -> None:
        log.info("Shutdown signal received. Stopping scheduler.")
        scheduler.shutdown(wait=False)
        sys.exit(0)

    signal.signal(signal.SIGTERM, _shutdown)
    signal.signal(signal.SIGINT, _shutdown)

    log.info(
        "Scheduler started. Next run in %d seconds.",
        settings.poll_interval_seconds,
    )
    scheduler.start()


if __name__ == "__main__":
    main()
