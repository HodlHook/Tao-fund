"""
Scanner router — promoted live signal detection for all subnets.

Registered at /api/v1/scanner. The scanner is intentionally backed by the same
shared rules used by position-tracker dry-run inserts so UI signals and tracked
positions do not drift.
"""

from __future__ import annotations

from fastapi import APIRouter

from src.api.schemas import (
    ScannerDryRunCandidate,
    ScannerDryRunResponse,
    ScannerDryRunStrategySummary,
    ScannerSignal,
)
from src.db.connection import get_session
from src.trading_signals import build_dry_run_report, load_promoted_scanner_signals

router = APIRouter()


@router.get("", response_model=list[ScannerSignal])
def scanner():
    """
    Live scanner for promoted A/B/C/C1 rules.

    A is delayed-confirmed. B is promoted N2-v3. C and C1 match the promoted
    backtest triggers. This endpoint only reports signals; it does not insert
    or execute positions.
    """
    with get_session() as session:
        rows = load_promoted_scanner_signals(session)

    return [
        ScannerSignal(
            netuid=row.netuid,
            name=row.name,
            price=round(row.price, 10),
            pool_tao=round(row.pool_tao, 2),
            pchg7=round(row.pchg7, 1) if row.pchg7 is not None else None,
            rchg7=round(row.rchg7, 1) if row.rchg7 is not None else None,
            range30=round(row.range30, 1) if row.range30 is not None else None,
            price_pct_of_ath=round(row.price_pct_of_ath, 1) if row.price_pct_of_ath is not None else None,
            parabolic_score=round(row.parabolic_score, 1) if row.parabolic_score is not None else None,
            flow_score=round(row.flow_score, 1) if row.flow_score is not None else None,
            signals=row.signals,
            days_active=row.days_active,
        )
        for row in rows
    ]


@router.get("/dry-run", response_model=ScannerDryRunResponse)
def scanner_dry_run():
    """Show what promoted scanner rows would insert without writing anything."""
    with get_session() as session:
        report = build_dry_run_report(session)

    by_strategy = [
        ScannerDryRunStrategySummary(
            strategy=strategy,
            signals=int(values["signals"]),
            already_open=int(values["already_open"]),
            would_insert=int(values["would_insert"]),
            blocked_by_risk=int(values["blocked_by_risk"]),
            required_tao=float(values["required_tao"]),
        )
        for strategy, values in sorted(report.by_strategy.items())
    ]

    return ScannerDryRunResponse(
        total_signal_rows=report.total_signal_rows,
        already_open_rows=report.already_open_rows,
        would_insert_rows=report.would_insert_rows,
        blocked_by_risk_rows=report.blocked_by_risk_rows,
        required_tao=report.required_tao,
        open_tao=report.open_tao,
        risk_passed=report.risk_passed,
        risk_messages=report.risk_messages,
        limits={
            "max_new_tao": report.limits.max_new_tao,
            "max_total_open_tao": report.limits.max_total_open_tao,
            "max_new_positions": report.limits.max_new_positions,
        },
        by_strategy=by_strategy,
        candidates=[
            ScannerDryRunCandidate(
                netuid=row.netuid,
                name=row.name,
                strategy=row.strategy,
                scanner_label=row.scanner_label,
                entry_price=row.entry_price,
                size_tao=row.size_tao,
                already_open=row.already_open,
                would_insert=row.would_insert,
                risk_status=row.risk_status,
                risk_reason=row.risk_reason,
                approval_required=row.approval_required,
                open_trade_id=row.open_trade_id,
                open_entry_date=row.open_entry_date,
                open_pnl_tao=row.open_pnl_tao,
                pchg7=row.pchg7,
                rchg7=row.rchg7,
                range30=row.range30,
                price_pct_of_ath=row.price_pct_of_ath,
                parabolic_score=row.parabolic_score,
                flow_score=row.flow_score,
                score_slope=row.score_slope,
                days_active=row.days_active,
            )
            for row in report.candidates
        ],
    )
