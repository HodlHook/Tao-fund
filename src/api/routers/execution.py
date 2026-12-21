"""Read-only execution ledger and reconciliation status.

This intentionally does not submit wallet transactions. It exposes the audit
trail needed before real execution is ever connected.
"""

from __future__ import annotations

import json
from datetime import date

from fastapi import APIRouter, HTTPException, Query
from sqlalchemy import text
from sqlalchemy.dialects.postgresql import insert as pg_insert

from src.api.schemas import (
    ExecutionActionRequest,
    ExecutionActionResponse,
    ExecutionLedgerEntry,
    ExecutionLedgerResponse,
    ExecutionLedgerSummary,
    ExecutionProposalResponse,
    ParityStatusResponse,
)
from src.backtest.scanner_parity_report import run_chronological_report, run_report
from src.db.models import BacktestTrade
from src.trading_signals import build_dry_run_report
from src.config import settings
from src.db.connection import get_session

router = APIRouter(prefix="/execution")


def _summary(session) -> ExecutionLedgerSummary:
    status_rows = session.execute(
        text("""
            SELECT status, COUNT(*) AS count
            FROM trade_execution_ledger
            GROUP BY status
        """)
    ).mappings().all()
    action_rows = session.execute(
        text("""
            SELECT action, COUNT(*) AS count
            FROM trade_execution_ledger
            GROUP BY action
        """)
    ).mappings().all()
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
        warnings.append("Wallet execution is disabled; ledger is audit/read-only.")
    if int(totals["pending_reconciliation"] or 0) > 0:
        warnings.append("Some ledger events are pending reconciliation.")
    if int(orphaned or 0) > 0:
        warnings.append("Some ledger events reference generated backtest rows that were replaced.")

    return ExecutionLedgerSummary(
        wallet_execution_enabled=settings.wallet_execution_enabled,
        total_events=int(totals["total_events"] or 0),
        by_status={str(row["status"]): int(row["count"]) for row in status_rows},
        by_action={str(row["action"]): int(row["count"]) for row in action_rows},
        pending_reconciliation=int(totals["pending_reconciliation"] or 0),
        orphaned_trade_refs=int(orphaned or 0),
        real_fill_events=int(totals["real_fill_events"] or 0),
        warnings=warnings,
    )


@router.get("/ledger", response_model=ExecutionLedgerResponse)
def execution_ledger(limit: int = Query(default=100, ge=1, le=500)):
    """Read-only ledger for approved tracked inserts and future real fill events."""
    with get_session() as session:
        summary = _summary(session)
        rows = session.execute(
            text("""
                SELECT
                    id, trade_id, strategy, netuid, action, status,
                    requested_size_tao, requested_price, filled_size_tao, filled_price,
                    operator, approval_note, tx_hash, error_message, event_payload,
                    created_at, updated_at
                FROM trade_execution_ledger
                ORDER BY created_at DESC, id DESC
                LIMIT :limit
            """),
            {"limit": limit},
        ).mappings().all()

    return ExecutionLedgerResponse(
        summary=summary,
        entries=[ExecutionLedgerEntry(**dict(row)) for row in rows],
    )


@router.get("/parity", response_model=ParityStatusResponse)
def parity_status(
    limit: int = Query(default=10, ge=1, le=100),
    chronological: bool = Query(default=True),
):
    """Latest historical scanner/backtest parity status."""
    run = run_chronological_report if chronological else run_report
    report = run(limit=limit)
    return ParityStatusResponse(
        passed=report.passed,
        days_checked=report.days_checked,
        expected_signals=report.expected_signals,
        matched_signals=report.matched_signals,
        missing_signals=report.missing_signals,
        extra_signals=report.extra_signals,
        failed_days=report.failed_days,
    )


@router.post("/proposals", response_model=ExecutionProposalResponse)
def seed_proposals(body: ExecutionActionRequest):
    """
    Seed proposed paper-tracked inserts from the current dry-run.

    This writes ledger proposals only. It does not insert trades and does not
    submit wallet transactions.
    """
    operator = body.operator.strip()
    if not operator:
        raise HTTPException(status_code=400, detail="operator is required")

    with get_session() as session:
        report = build_dry_run_report(session)
        candidates = [row for row in report.candidates if row.would_insert]
        existing = {
            (str(row["strategy"]), int(row["netuid"]))
            for row in session.execute(
                text("""
                    SELECT strategy, netuid
                    FROM trade_execution_ledger
                    WHERE action = 'tracked_insert'
                      AND status = 'proposed'
                """)
            ).mappings().all()
        }

        created = 0
        skipped = 0
        for row in candidates:
            if (row.strategy, row.netuid) in existing:
                skipped += 1
                continue
            session.execute(
                text("""
                    INSERT INTO trade_execution_ledger (
                        strategy, netuid, action, status,
                        requested_size_tao, requested_price, operator, approval_note,
                        event_payload
                    )
                    VALUES (
                        :strategy, :netuid, 'tracked_insert', 'proposed',
                        :requested_size_tao, :requested_price, :operator, :approval_note,
                        CAST(:event_payload AS json)
                    )
                """),
                {
                    "strategy": row.strategy,
                    "netuid": row.netuid,
                    "requested_size_tao": row.size_tao,
                    "requested_price": row.entry_price,
                    "operator": operator,
                    "approval_note": body.note,
                    "event_payload": json.dumps({
                        "scanner_label": row.scanner_label,
                        "name": row.name,
                        "risk_status": row.risk_status,
                        "limits": {
                            "max_new_tao": report.limits.max_new_tao,
                            "max_total_open_tao": report.limits.max_total_open_tao,
                            "max_new_positions": report.limits.max_new_positions,
                        },
                        "features": {
                            "pchg7": row.pchg7,
                            "rchg7": row.rchg7,
                            "range30": row.range30,
                            "price_pct_of_ath": row.price_pct_of_ath,
                            "parabolic_score": row.parabolic_score,
                            "flow_score": row.flow_score,
                            "score_slope": row.score_slope,
                        },
                    }, sort_keys=True),
                },
            )
            created += 1

    return ExecutionProposalResponse(
        created=created,
        skipped=skipped,
        message=f"Created {created} proposal(s); skipped {skipped}.",
    )


@router.post("/ledger/{ledger_id}/approve", response_model=ExecutionActionResponse)
def approve_proposal(ledger_id: int, body: ExecutionActionRequest):
    """
    Approve a proposed paper-tracked insert.

    This creates a tracked Open row only. Wallet execution remains disabled.
    """
    operator = body.operator.strip()
    if not operator:
        raise HTTPException(status_code=400, detail="operator is required")
    if settings.wallet_execution_enabled:
        raise HTTPException(status_code=400, detail="wallet execution is not supported by this endpoint")

    today = date.today()
    with get_session() as session:
        row = session.execute(
            text("""
                SELECT *
                FROM trade_execution_ledger
                WHERE id = :id
                FOR UPDATE
            """),
            {"id": ledger_id},
        ).mappings().first()
        if row is None:
            raise HTTPException(status_code=404, detail="ledger event not found")
        if row["action"] != "tracked_insert" or row["status"] != "proposed":
            raise HTTPException(status_code=400, detail="only proposed tracked inserts can be approved")

        open_exists = session.execute(
            text("""
                SELECT 1
                FROM backtest_trades
                WHERE strategy = :strategy AND netuid = :netuid AND status = 'Open'
                LIMIT 1
            """),
            {"strategy": row["strategy"], "netuid": row["netuid"]},
        ).first()
        if open_exists:
            session.execute(
                text("""
                    UPDATE trade_execution_ledger
                    SET status = 'skipped_already_open',
                        operator = :operator,
                        approval_note = COALESCE(:note, approval_note),
                        updated_at = NOW()
                    WHERE id = :id
                """),
                {"id": ledger_id, "operator": operator, "note": body.note},
            )
            return ExecutionActionResponse(
                id=ledger_id,
                status="skipped_already_open",
                trade_id=None,
                message="Skipped because this strategy/netuid is already open.",
            )

        price = float(row["requested_price"])
        size = float(row["requested_size_tao"])
        result = session.execute(
            pg_insert(BacktestTrade)
            .values(
                strategy=row["strategy"],
                netuid=row["netuid"],
                entry_date=today,
                entry_price=price,
                size_tao=size,
                status="Open",
                remaining_alpha_qty=size / price,
                realized_tao=0.0,
                partial_take_profit=False,
            )
            .on_conflict_do_nothing(
                index_elements=["strategy", "netuid", "entry_date"]
            )
            .returning(BacktestTrade.id)
        )
        trade_id = result.scalar_one_or_none()
        if trade_id is None:
            raise HTTPException(status_code=409, detail="tracked insert conflicted with existing generated row")

        session.execute(
            text("""
                UPDATE trade_execution_ledger
                SET trade_id = :trade_id,
                    status = 'approved_inserted',
                    operator = :operator,
                    approval_note = COALESCE(:note, approval_note),
                    updated_at = NOW()
                WHERE id = :id
            """),
            {"id": ledger_id, "trade_id": int(trade_id), "operator": operator, "note": body.note},
        )

    return ExecutionActionResponse(
        id=ledger_id,
        status="approved_inserted",
        trade_id=int(trade_id),
        message="Approved and inserted tracked paper position.",
    )


@router.post("/ledger/{ledger_id}/reject", response_model=ExecutionActionResponse)
def reject_proposal(ledger_id: int, body: ExecutionActionRequest):
    """Reject a proposed paper-tracked insert."""
    operator = body.operator.strip()
    if not operator:
        raise HTTPException(status_code=400, detail="operator is required")

    with get_session() as session:
        row = session.execute(
            text("""
                SELECT action, status
                FROM trade_execution_ledger
                WHERE id = :id
                FOR UPDATE
            """),
            {"id": ledger_id},
        ).mappings().first()
        if row is None:
            raise HTTPException(status_code=404, detail="ledger event not found")
        if row["action"] != "tracked_insert" or row["status"] != "proposed":
            raise HTTPException(status_code=400, detail="only proposed tracked inserts can be rejected")
        session.execute(
            text("""
                UPDATE trade_execution_ledger
                SET status = 'rejected',
                    operator = :operator,
                    approval_note = COALESCE(:note, approval_note),
                    updated_at = NOW()
                WHERE id = :id
            """),
            {"id": ledger_id, "operator": operator, "note": body.note},
        )

    return ExecutionActionResponse(
        id=ledger_id,
        status="rejected",
        trade_id=None,
        message="Proposal rejected.",
    )
