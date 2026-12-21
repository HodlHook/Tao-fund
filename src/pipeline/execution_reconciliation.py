"""Read-only execution-ledger reconciliation report.

This does not submit transactions. It checks whether ledger rows are complete
enough for audit/reconciliation before wallet execution is ever enabled.
"""

from __future__ import annotations

import argparse
import json

from sqlalchemy import text

from src.config import settings
from src.db.connection import get_session


def run() -> dict:
    with get_session() as session:
        totals = session.execute(
            text("""
                SELECT
                    COUNT(*) AS total_events,
                    COUNT(*) FILTER (
                        WHERE status IN ('proposed', 'approved', 'submitted', 'pending_fill', 'retry_pending')
                    ) AS pending_reconciliation,
                    COUNT(*) FILTER (
                        WHERE filled_size_tao IS NOT NULL OR filled_price IS NOT NULL OR tx_hash IS NOT NULL
                    ) AS real_fill_events
                FROM trade_execution_ledger
            """)
        ).mappings().one()
        orphaned = session.execute(
            text("""
                SELECT COUNT(*) AS count
                FROM trade_execution_ledger tel
                LEFT JOIN backtest_trades bt ON bt.id = tel.trade_id
                WHERE tel.trade_id IS NOT NULL AND bt.id IS NULL
            """)
        ).scalar_one()

    warnings: list[str] = []
    if not settings.wallet_execution_enabled:
        warnings.append("wallet_execution_disabled")
    if int(totals["pending_reconciliation"] or 0) > 0:
        warnings.append("pending_reconciliation")
    if int(orphaned or 0) > 0:
        warnings.append("orphaned_trade_refs")

    return {
        "wallet_execution_enabled": settings.wallet_execution_enabled,
        "total_events": int(totals["total_events"] or 0),
        "pending_reconciliation": int(totals["pending_reconciliation"] or 0),
        "orphaned_trade_refs": int(orphaned or 0),
        "real_fill_events": int(totals["real_fill_events"] or 0),
        "warnings": warnings,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Read-only execution-ledger reconciliation report.")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    report = run()
    if args.json:
        print(json.dumps(report, indent=2, sort_keys=True))
        return

    print("EXECUTION RECONCILIATION")
    print(f"wallet execution:       {'enabled' if report['wallet_execution_enabled'] else 'disabled'}")
    print(f"ledger events:          {report['total_events']}")
    print(f"pending reconciliation: {report['pending_reconciliation']}")
    print(f"orphaned trade refs:    {report['orphaned_trade_refs']}")
    print(f"real fill events:       {report['real_fill_events']}")
    if report["warnings"]:
        print("warnings:               " + ", ".join(report["warnings"]))


if __name__ == "__main__":
    main()
