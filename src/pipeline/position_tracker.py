"""
Live position tracker — runs after each epoch's scoring step.

Two jobs:
  1. Close open backtest positions when Trail-25 stop is hit using live price data.
  2. Insert new Scanner signals as Open trades so Charts shows them immediately.

Trail stop logic mirrors the chart API exactly:
  - A / C / C1 : static Trail-25
  - N2 (B)     : Trail-25 with V4 tighten (trail → 15% when score drops below 45
                  at a weekly checkpoint inside the trade)
"""

from __future__ import annotations

import argparse
import json
import logging
from datetime import date
from typing import NamedTuple

from sqlalchemy import text
from sqlalchemy.dialects.postgresql import insert as pg_insert

from src.db.connection import get_session
from src.db.models import BacktestTrade
from src.trading_signals import (
    POSITION_SIZE_TAO,
    RiskLimits,
    build_dry_run_report,
    default_risk_limits,
    load_promoted_scanner_signals,
    to_position_signal_rows,
)

log = logging.getLogger(__name__)

# Position sizes by strategy (TAO per trade)
_SIZE = POSITION_SIZE_TAO
_C1_TP_PRICE_MULTIPLE = 26.0  # +25x profit on the original cost basis.
_C1_TP_FRACTION = 0.5


class _PriceRow(NamedTuple):
    date: str
    price: float


class _ScoreRow(NamedTuple):
    date: str
    score: float


class _ReplayResult(NamedTuple):
    exit_date: str | None
    exit_price: float | None
    pnl: float | None
    return_pct: float | None
    realized_tao: float
    remaining_alpha_qty: float
    partial_take_profit: bool
    partial_take_profit_date: str | None
    partial_take_profit_price: float | None


# ── Helpers ────────────────────────────────────────────────────────────────────

def _price_series(session, netuid: int, from_date: str) -> list[_PriceRow]:
    """One price per calendar day for netuid, from from_date to today."""
    rows = session.execute(
        text("""
            SELECT DISTINCT ON (block_day)
                ('2025-02-14'::date + ((block_number - 4920000) / 7200)::int) AS block_day,
                alpha_price_tao
            FROM subnet_pool_snapshots
            WHERE netuid = :n
              AND alpha_price_tao IS NOT NULL AND alpha_price_tao > 0
              AND ('2025-02-14'::date + ((block_number - 4920000) / 7200)::int) >= CAST(:fd AS date)
            ORDER BY block_day, block_number DESC
        """),
        {"n": netuid, "fd": from_date},
    ).mappings().all()
    return [_PriceRow(str(r["block_day"]), float(r["alpha_price_tao"])) for r in rows]


def _score_series(session, netuid: int) -> list[_ScoreRow]:
    """Weekly parabolic scores for netuid (used for N2 V4 tighten check)."""
    rows = session.execute(
        text("""
            SELECT DISTINCT ON (block_day)
                ('2025-02-14'::date + ((block_number - 4920000) / 7200)::int) AS block_day,
                parabolic_score
            FROM subnet_scores
            WHERE netuid = :n AND parabolic_score IS NOT NULL
            ORDER BY block_day, block_number DESC
        """),
        {"n": netuid},
    ).mappings().all()
    return [_ScoreRow(str(r["block_day"]), float(r["parabolic_score"])) for r in rows]


def _score_at(scores: list[_ScoreRow], d: str) -> float | None:
    """Latest score on or before date d."""
    best: float | None = None
    for s in scores:
        if s.date <= d:
            best = s.score
        else:
            break
    return best


def _trail_stop_hit(
    prices: list[_PriceRow],
    entry_date: str,
    entry_price: float,
    strategy: str,
    scores: list[_ScoreRow],
) -> tuple[str, float] | None:
    """
    Replay trail-25 from entry_date through prices.
    Returns (exit_date, exit_price) if stop was hit, else None.
    """
    peak = entry_price
    trail_pct = 0.25
    day_idx = 0

    for p in prices:
        if p.date < entry_date:
            continue

        price = p.price

        # N2 V4: every 7th in-trade day, tighten if score < 45
        if strategy == "N2" and day_idx > 0 and day_idx % 7 == 0:
            sc = _score_at(scores, p.date)
            if sc is not None and sc < 45:
                trail_pct = 0.15

        stop = peak * (1 - trail_pct)

        if price < stop:
            return p.date, price

        if price > peak:
            peak = price

        day_idx += 1

    return None


def _replay_trade(
    prices: list[_PriceRow],
    entry_date: str,
    entry_price: float,
    strategy: str,
    scores: list[_ScoreRow],
    size_tao: float,
    realized_tao: float | None = None,
    remaining_alpha_qty: float | None = None,
    partial_take_profit: bool = False,
    partial_take_profit_date: str | None = None,
    partial_take_profit_price: float | None = None,
) -> _ReplayResult:
    """
    Replay a tracked position, including C1 partial TP state.

    C1 sells 50% of remaining alpha at entry * 26 (+25x profit multiple), then
    trails the rest. PnL is computed from realized TAO plus remaining alpha value.
    """
    peak = entry_price
    trail_pct = 0.25
    day_idx = 0
    realized = float(realized_tao or 0.0)
    partial_done = bool(partial_take_profit)
    base_alpha_qty = size_tao / entry_price
    remaining_qty = (
        float(remaining_alpha_qty)
        if remaining_alpha_qty is not None and remaining_alpha_qty > 0
        else base_alpha_qty * (1 - _C1_TP_FRACTION) if partial_done and strategy == "C1" else base_alpha_qty
    )
    partial_date = partial_take_profit_date
    partial_price = partial_take_profit_price

    for p in prices:
        if p.date < entry_date:
            continue

        price = p.price

        if (
            strategy == "C1"
            and not partial_done
            and price >= entry_price * _C1_TP_PRICE_MULTIPLE
        ):
            sold_qty = remaining_qty * _C1_TP_FRACTION
            realized += sold_qty * price
            remaining_qty -= sold_qty
            partial_done = True
            partial_date = p.date
            partial_price = price

        # N2 V4: every 7th in-trade day, tighten if score < 45
        if strategy == "N2" and day_idx > 0 and day_idx % 7 == 0:
            sc = _score_at(scores, p.date)
            if sc is not None and sc < 45:
                trail_pct = 0.15

        stop = peak * (1 - trail_pct)

        if price < stop:
            proceeds = realized + remaining_qty * price
            pnl = proceeds - size_tao
            return_pct = pnl / size_tao * 100 if size_tao else None
            return _ReplayResult(
                exit_date=p.date,
                exit_price=price,
                pnl=pnl,
                return_pct=return_pct,
                realized_tao=realized,
                remaining_alpha_qty=remaining_qty,
                partial_take_profit=partial_done,
                partial_take_profit_date=partial_date,
                partial_take_profit_price=partial_price,
            )

        if price > peak:
            peak = price

        day_idx += 1

    return _ReplayResult(
        exit_date=None,
        exit_price=None,
        pnl=None,
        return_pct=None,
        realized_tao=realized,
        remaining_alpha_qty=remaining_qty,
        partial_take_profit=partial_done,
        partial_take_profit_date=partial_date,
        partial_take_profit_price=partial_price,
    )


# ── Job 1 — close open positions ───────────────────────────────────────────────

def close_stopped_positions() -> int:
    """
    Check all Open trades. Close any where the trail stop has been hit.
    Returns number of positions closed.
    """
    with get_session() as session:
        open_trades = session.execute(
            text("""
                SELECT
                    id, strategy, netuid, entry_date, entry_price, size_tao,
                    realized_tao, remaining_alpha_qty, partial_take_profit,
                    partial_take_profit_date, partial_take_profit_price
                FROM backtest_trades
                WHERE status = 'Open'
                ORDER BY netuid, entry_date
            """)
        ).mappings().all()

    if not open_trades:
        return 0

    # Batch: load price + score series per unique netuid
    netuids = list({r["netuid"] for r in open_trades})
    price_cache: dict[int, list[_PriceRow]] = {}
    score_cache: dict[int, list[_ScoreRow]] = {}

    with get_session() as session:
        for netuid in netuids:
            # Find earliest entry date for this netuid to minimise data fetched
            earliest = min(
                str(r["entry_date"])
                for r in open_trades if r["netuid"] == netuid
            )
            price_cache[netuid] = _price_series(session, netuid, earliest)
            score_cache[netuid] = _score_series(session, netuid)

    closed = 0
    for t in open_trades:
        netuid   = t["netuid"]
        strategy = t["strategy"]
        entry_d  = str(t["entry_date"])
        entry_p  = float(t["entry_price"])
        size     = float(t["size_tao"])

        prices = price_cache.get(netuid, [])
        scores = score_cache.get(netuid, [])

        replay = _replay_trade(
            prices=prices,
            entry_date=entry_d,
            entry_price=entry_p,
            strategy=strategy,
            scores=scores,
            size_tao=size,
            realized_tao=t["realized_tao"],
            remaining_alpha_qty=t["remaining_alpha_qty"],
            partial_take_profit=bool(t["partial_take_profit"]),
            partial_take_profit_date=str(t["partial_take_profit_date"]) if t["partial_take_profit_date"] else None,
            partial_take_profit_price=t["partial_take_profit_price"],
        )

        partial_changed = (
            replay.partial_take_profit
            and not bool(t["partial_take_profit"])
        )

        if replay.exit_date is None:
            if not partial_changed:
                continue
            with get_session() as session:
                session.execute(
                    text("""
                        UPDATE backtest_trades
                        SET realized_tao = :realized_tao,
                            remaining_alpha_qty = :remaining_alpha_qty,
                            partial_take_profit = TRUE,
                            partial_take_profit_date = CAST(:partial_date AS date),
                            partial_take_profit_price = :partial_price,
                            pnl = :mark_pnl,
                            return_pct = :mark_ret
                        WHERE id = :id
                    """),
                    {
                        "id": t["id"],
                        "realized_tao": replay.realized_tao,
                        "remaining_alpha_qty": replay.remaining_alpha_qty,
                        "partial_date": replay.partial_take_profit_date,
                        "partial_price": replay.partial_take_profit_price,
                        "mark_pnl": replay.realized_tao + replay.remaining_alpha_qty * float(replay.partial_take_profit_price or entry_p) - size,
                        "mark_ret": (replay.realized_tao + replay.remaining_alpha_qty * float(replay.partial_take_profit_price or entry_p) - size) / size * 100,
                    },
                )
            log.info(
                "C1 partial TP netuid=%d: entry=%s tp=%s price=%.8f realized=%.4f",
                netuid,
                entry_d,
                replay.partial_take_profit_date,
                float(replay.partial_take_profit_price or 0),
                replay.realized_tao,
            )
            continue

        with get_session() as session:
            session.execute(
                text("""
                    UPDATE backtest_trades
                    SET status     = 'Closed',
                        exit_date  = CAST(:exit_d AS date),
                        exit_price = :exit_p,
                        pnl        = :pnl,
                        return_pct = :ret,
                        realized_tao = :realized_tao,
                        remaining_alpha_qty = :remaining_alpha_qty,
                        partial_take_profit = :partial_take_profit,
                        partial_take_profit_date = CAST(:partial_date AS date),
                        partial_take_profit_price = :partial_price
                    WHERE id = :id
                """),
                {
                    "id":     t["id"],
                    "exit_d": replay.exit_date,
                    "exit_p": replay.exit_price,
                    "pnl":    replay.pnl,
                    "ret":    replay.return_pct,
                    "realized_tao": replay.realized_tao,
                    "remaining_alpha_qty": replay.remaining_alpha_qty,
                    "partial_take_profit": replay.partial_take_profit,
                    "partial_date": replay.partial_take_profit_date,
                    "partial_price": replay.partial_take_profit_price,
                },
            )

        log.info(
            "Closed %s netuid=%d: entry=%s exit=%s ret=%.1f%%",
            strategy, netuid, entry_d, replay.exit_date, float(replay.return_pct or 0),
        )
        closed += 1

    return closed


# ── Job 2 — insert new signals as open trades ──────────────────────────────────

def _current_signals(session) -> list[dict]:
    """
    Shared promoted scanner signal logic against DB — returns list of
    {netuid, strategy(DB name), entry_price, today_date}.
    """
    return to_position_signal_rows(load_promoted_scanner_signals(session))


def _risk_limits_from_values(
    max_new_tao: float | None = None,
    max_total_open_tao: float | None = None,
    max_new_positions: int | None = None,
) -> RiskLimits:
    base = default_risk_limits()
    return RiskLimits(
        max_new_tao=base.max_new_tao if max_new_tao is None else max_new_tao,
        max_total_open_tao=base.max_total_open_tao if max_total_open_tao is None else max_total_open_tao,
        max_new_positions=base.max_new_positions if max_new_positions is None else max_new_positions,
    )


def _insert_ledger_event(
    session,
    *,
    trade_id: int | None,
    strategy: str,
    netuid: int,
    action: str,
    status: str,
    requested_size_tao: float,
    requested_price: float,
    operator: str,
    approval_note: str | None,
    event_payload: dict,
) -> None:
    session.execute(
        text("""
            INSERT INTO trade_execution_ledger (
                trade_id, strategy, netuid, action, status,
                requested_size_tao, requested_price, operator, approval_note,
                event_payload
            )
            VALUES (
                :trade_id, :strategy, :netuid, :action, :status,
                :requested_size_tao, :requested_price, :operator, :approval_note,
                CAST(:event_payload AS json)
            )
        """),
        {
            "trade_id": trade_id,
            "strategy": strategy,
            "netuid": netuid,
            "action": action,
            "status": status,
            "requested_size_tao": requested_size_tao,
            "requested_price": requested_price,
            "operator": operator,
            "approval_note": approval_note,
            "event_payload": json.dumps(event_payload, sort_keys=True),
        },
    )


def insert_new_signals(
    *,
    operator: str | None,
    approval_note: str | None = None,
    risk_limits: RiskLimits | None = None,
) -> int:
    """
    For each active Scanner signal, insert an Open trade if no Open trade
    already exists for that (strategy, netuid) combination.
    Returns number of new trades inserted.
    """
    if not operator or not operator.strip():
        raise ValueError("operator is required for approved tracked inserts")

    inserted = 0
    today = date.today()

    with get_session() as session:
        report = build_dry_run_report(session, risk_limits)
        approved = [row for row in report.candidates if row.would_insert]

        for row in approved:
            result = session.execute(
                pg_insert(BacktestTrade)
                .values(
                    strategy=row.strategy,
                    netuid=row.netuid,
                    entry_date=today,
                    entry_price=row.entry_price,
                    size_tao=row.size_tao,
                    status="Open",
                    remaining_alpha_qty=row.size_tao / row.entry_price,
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
                continue

            _insert_ledger_event(
                session,
                trade_id=int(trade_id),
                strategy=row.strategy,
                netuid=row.netuid,
                action="tracked_insert",
                status="approved_inserted",
                requested_size_tao=row.size_tao,
                requested_price=row.entry_price,
                operator=operator.strip(),
                approval_note=approval_note,
                event_payload={
                    "scanner_label": row.scanner_label,
                    "risk_status": row.risk_status,
                    "limits": {
                        "max_new_tao": report.limits.max_new_tao,
                        "max_total_open_tao": report.limits.max_total_open_tao,
                        "max_new_positions": report.limits.max_new_positions,
                    },
                },
            )

            log.info(
                "Inserted approved Open trade: %s netuid=%d entry=%.8f operator=%s",
                row.strategy, row.netuid, row.entry_price, operator.strip(),
            )
            inserted += 1

    return inserted


def dry_run_new_signals(risk_limits: RiskLimits | None = None) -> dict:
    """Return promoted scanner insert plan without writing to backtest_trades."""
    with get_session() as session:
        report = build_dry_run_report(session, risk_limits)
    return {
        "total_signal_rows": report.total_signal_rows,
        "already_open_rows": report.already_open_rows,
        "would_insert_rows": report.would_insert_rows,
        "blocked_by_risk_rows": report.blocked_by_risk_rows,
        "required_tao": report.required_tao,
        "open_tao": report.open_tao,
        "risk_passed": report.risk_passed,
        "risk_messages": report.risk_messages,
        "limits": {
            "max_new_tao": report.limits.max_new_tao,
            "max_total_open_tao": report.limits.max_total_open_tao,
            "max_new_positions": report.limits.max_new_positions,
        },
        "by_strategy": report.by_strategy,
        "candidates": [candidate.__dict__ for candidate in report.candidates],
    }


def _print_dry_run(report: dict) -> None:
    print("\nPROMOTED SCANNER DRY-RUN")
    print(f"signal rows:   {report['total_signal_rows']}")
    print(f"already open:  {report['already_open_rows']}")
    print(f"would insert:  {report['would_insert_rows']}")
    print(f"risk blocked:  {report['blocked_by_risk_rows']}")
    print(f"required TAO:  {report['required_tao']:.2f}")
    print(f"open TAO:      {report['open_tao']:.2f}")
    print(
        "limits:        "
        f"new≤{report['limits']['max_new_tao']:.2f} TAO, "
        f"open≤{report['limits']['max_total_open_tao']:.2f} TAO, "
        f"positions≤{report['limits']['max_new_positions']}"
    )
    print()
    print("strategy signals open insert blocked tao")
    for strategy, row in sorted(report["by_strategy"].items()):
        print(
            f"{strategy:>8} {int(row['signals']):>7} "
            f"{int(row['already_open']):>4} {int(row['would_insert']):>6} "
            f"{int(row['blocked_by_risk']):>7} "
            f"{float(row['required_tao']):>4.1f}"
        )
    if report["risk_messages"]:
        print()
        print("risk blocks")
        for message in report["risk_messages"]:
            print(f"  {message}")
    print()
    print("would insert")
    for row in report["candidates"]:
        if not row["would_insert"]:
            continue
        print(
            f"  {row['strategy']:<3} netuid={row['netuid']:<3} "
            f"size={row['size_tao']:.2f} price={row['entry_price']:.10f} "
            f"name={row['name'] or '-'}"
        )


# ── Combined entry point ───────────────────────────────────────────────────────

def run_position_tracker(
    *,
    apply_open_signals: bool = False,
    operator: str | None = None,
    approval_note: str | None = None,
    risk_limits: RiskLimits | None = None,
) -> dict[str, int]:
    """
    Run tracker jobs.

    Pipeline/default mode closes stops only. New tracked positions require an
    explicit operator-approved call so inserts cannot happen silently.
    """
    closed = close_stopped_positions()
    inserted = (
        insert_new_signals(
            operator=operator,
            approval_note=approval_note,
            risk_limits=risk_limits,
        )
        if apply_open_signals
        else 0
    )
    log.info("Position tracker: closed=%d  inserted=%d", closed, inserted)
    return {"positions_closed": closed, "positions_inserted": inserted}


def main() -> None:
    parser = argparse.ArgumentParser(description="Promoted scanner position tracker")
    parser.add_argument("--dry-run", action="store_true", help="Show what would be inserted. This is the default.")
    parser.add_argument("--json", action="store_true", help="Print dry-run report as JSON.")
    parser.add_argument("--close-stops", action="store_true", help="Close tracked open positions whose stop is hit.")
    parser.add_argument("--apply-open-signals", action="store_true", help="Insert new promoted scanner signals as Open tracked trades.")
    parser.add_argument("--run-all", action="store_true", help="Close stops, then insert new promoted scanner signals.")
    parser.add_argument("--confirm-insert", action="store_true", help="Required with --apply-open-signals or --run-all.")
    parser.add_argument("--operator", help="Operator name required with --confirm-insert.")
    parser.add_argument("--approval-note", help="Optional reason/reference recorded in the execution ledger.")
    parser.add_argument("--max-new-tao", type=float, help="Maximum TAO allowed for new inserts in this run.")
    parser.add_argument("--max-total-open-tao", type=float, help="Maximum total tracked open TAO after inserts.")
    parser.add_argument("--max-new-positions", type=int, help="Maximum new tracked positions in this run.")
    args = parser.parse_args()
    risk_limits = _risk_limits_from_values(
        max_new_tao=args.max_new_tao,
        max_total_open_tao=args.max_total_open_tao,
        max_new_positions=args.max_new_positions,
    )

    if args.run_all:
        if not args.confirm_insert:
            raise SystemExit("--run-all requires --confirm-insert")
        if not args.operator:
            raise SystemExit("--run-all requires --operator")
        result = run_position_tracker(
            apply_open_signals=True,
            operator=args.operator,
            approval_note=args.approval_note,
            risk_limits=risk_limits,
        )
        print(json.dumps(result, indent=2, sort_keys=True))
        return

    if args.close_stops:
        closed = close_stopped_positions()
        print(json.dumps({"positions_closed": closed}, indent=2, sort_keys=True))
        return

    if args.apply_open_signals:
        if not args.confirm_insert:
            raise SystemExit("--apply-open-signals requires --confirm-insert")
        if not args.operator:
            raise SystemExit("--apply-open-signals requires --operator")
        inserted = insert_new_signals(
            operator=args.operator,
            approval_note=args.approval_note,
            risk_limits=risk_limits,
        )
        print(json.dumps({"positions_inserted": inserted}, indent=2, sort_keys=True))
        return

    report = dry_run_new_signals(risk_limits)
    if args.json:
        print(json.dumps(report, indent=2, sort_keys=True, default=str))
    else:
        _print_dry_run(report)


if __name__ == "__main__":
    main()
