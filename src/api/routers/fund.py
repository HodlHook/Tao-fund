"""Fund operating-system API surfaces.

These endpoints aggregate existing scanner, backtest, ledger, score, and pool
data into operator-facing views. They do not introduce wallet execution.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from sqlalchemy import text

from src.backtest.robustness import Trade, calculate_robustness
from src.config import settings
from src.db.connection import get_session
from src.fund.product import (
    estimate_staking_carry,
    return_attribution,
    staking_recommendation,
    strategy_profile,
)
from src.trading_signals import POSITION_SIZE_TAO, DB_STRATEGY, default_risk_limits, load_promoted_scanner_signals

router = APIRouter()


class ManualTradeCreate(BaseModel):
    netuid: int
    strategy: str = "manual"
    source: str = "manual"
    entry_date: date
    entry_price: float
    size_tao: float
    alpha_qty: float
    notes: str | None = None


class ManualTradeUpdate(BaseModel):
    action: str
    event_date: date
    price: float | None = None
    alpha_qty: float | None = None
    tao_amount: float | None = None
    fees_tao: float = 0.0
    reason: str | None = None
    notes: str | None = None


class ManualStakingUpdate(BaseModel):
    is_staked: bool
    validator_hotkey: str | None = None
    stake_date: date | None = None
    unstake_date: date | None = None
    rewards_tao: float = 0.0
    notes: str | None = None


_TRACKED_TABLES_SQL = """
CREATE TABLE IF NOT EXISTS tracked_positions (
    id BIGSERIAL PRIMARY KEY,
    netuid SMALLINT NOT NULL,
    strategy VARCHAR(16) NOT NULL DEFAULT 'manual',
    source VARCHAR(64) NOT NULL DEFAULT 'manual',
    status VARCHAR(16) NOT NULL DEFAULT 'Open',
    entry_date DATE NOT NULL,
    entry_price DOUBLE PRECISION NOT NULL,
    size_tao DOUBLE PRECISION NOT NULL,
    alpha_qty DOUBLE PRECISION NOT NULL,
    remaining_alpha_qty DOUBLE PRECISION NOT NULL,
    realized_tao DOUBLE PRECISION NOT NULL DEFAULT 0,
    fees_tao DOUBLE PRECISION NOT NULL DEFAULT 0,
    notes TEXT,
    exit_date DATE,
    exit_price DOUBLE PRECISION,
    exit_reason TEXT,
    partial_take_profit BOOLEAN NOT NULL DEFAULT FALSE,
    partial_take_profit_date DATE,
    partial_take_profit_price DOUBLE PRECISION,
    is_staked BOOLEAN NOT NULL DEFAULT FALSE,
    validator_hotkey VARCHAR(128),
    stake_date DATE,
    unstake_date DATE,
    staking_rewards_tao DOUBLE PRECISION NOT NULL DEFAULT 0,
    staking_notes TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS tracked_position_events (
    id BIGSERIAL PRIMARY KEY,
    position_id BIGINT NOT NULL REFERENCES tracked_positions(id) ON DELETE CASCADE,
    event_type VARCHAR(24) NOT NULL,
    event_date DATE NOT NULL,
    price DOUBLE PRECISION,
    alpha_qty DOUBLE PRECISION,
    tao_amount DOUBLE PRECISION,
    fees_tao DOUBLE PRECISION NOT NULL DEFAULT 0,
    reason TEXT,
    notes TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS ix_tracked_positions_status ON tracked_positions (status, entry_date);
CREATE INDEX IF NOT EXISTS ix_tracked_positions_netuid ON tracked_positions (netuid, strategy);
CREATE INDEX IF NOT EXISTS ix_tracked_events_position ON tracked_position_events (position_id, event_date);
"""


def _ensure_tracked_tables(session) -> None:
    session.execute(text(_TRACKED_TABLES_SQL))


def _round(value: float | None, digits: int = 4) -> float | None:
    if value is None:
        return None
    return round(float(value), digits)


def _trade_rows(session) -> list[Trade]:
    rows = session.execute(
        text("""
            SELECT strategy, netuid, entry_date, size_tao, pnl, status
            FROM backtest_trades
            WHERE size_tao IS NOT NULL
        """)
    ).mappings().all()
    return [
        Trade(
            strategy=str(row["strategy"]),
            netuid=int(row["netuid"]),
            entry_date=row["entry_date"],
            size_tao=float(row["size_tao"] or 0),
            pnl_tao=float(row["pnl"] or 0),
            status=str(row["status"] or "Closed"),
        )
        for row in rows
    ]


def _strategy_scorecards(session) -> list[dict[str, Any]]:
    by_strategy: dict[str, list[Trade]] = defaultdict(list)
    for trade in _trade_rows(session):
        by_strategy[trade.strategy].append(trade)

    scorecards: list[dict[str, Any]] = []
    for strategy in sorted(by_strategy):
        metrics = calculate_robustness(strategy, by_strategy[strategy])
        profile = strategy_profile(strategy)
        scorecards.append({
            "strategy": profile,
            "trades": metrics.trades,
            "closed_trades": metrics.closed_trades,
            "open_trades": metrics.open_trades,
            "total_pnl_tao": _round(metrics.total_pnl_tao, 4),
            "closed_pnl_tao": _round(metrics.closed_pnl_tao, 4),
            "open_pnl_tao": _round(metrics.open_pnl_tao, 4),
            "roi_pct": _round(metrics.roi_pct, 2),
            "win_rate_pct": _round(metrics.win_rate_pct, 2),
            "median_return_pct": _round(metrics.median_return_pct, 2),
            "avg_return_pct": _round(metrics.avg_return_pct, 2),
            "average_loss_tao": _round(metrics.avg_loss_tao, 4),
            "profit_factor": _round(metrics.profit_factor, 3) if metrics.profit_factor != float("inf") else None,
            "top_winner_dependence_pct": _round(metrics.top1_share_pct, 2),
            "pnl_ex_top_winner_tao": _round(metrics.pnl_ex_top1_tao, 4),
            "pnl_ex_top5_tao": _round(metrics.pnl_ex_top5_tao, 4),
            "would_lose_without_top_winner": metrics.pnl_ex_top1_tao < 0,
            "approved_core": metrics.approved_core,
            "gate_failures": list(metrics.gate_failures),
            "typical_holding_time": profile["typical_holding_time"],
            "current_regime_fit": profile["regime_fit"],
        })
    return scorecards


def _open_position_rows(session) -> list[dict[str, Any]]:
    _ensure_tracked_tables(session)
    return list(session.execute(
        text("""
            WITH latest_pool AS (
                SELECT DISTINCT ON (netuid)
                    netuid, alpha_price_tao, tao_reserve, slippage_1k_tao
                FROM subnet_pool_snapshots
                WHERE alpha_price_tao IS NOT NULL
                ORDER BY netuid, block_number DESC
            ),
            latest_score AS (
                SELECT DISTINCT ON (netuid)
                    netuid, parabolic_score, flow_score, emission_yield_30d, yield_adjusted_score
                FROM subnet_scores
                ORDER BY netuid, block_number DESC
            )
            SELECT
                tp.id, tp.strategy, tp.source, tp.netuid, s.name,
                tp.entry_date, tp.entry_price, tp.size_tao,
                tp.realized_tao, tp.remaining_alpha_qty, tp.alpha_qty, tp.fees_tao,
                tp.notes, tp.exit_date, tp.exit_price, tp.exit_reason,
                tp.partial_take_profit, tp.partial_take_profit_date, tp.partial_take_profit_price,
                tp.is_staked, tp.validator_hotkey, tp.stake_date, tp.unstake_date,
                tp.staking_rewards_tao, tp.staking_notes,
                lp.alpha_price_tao AS current_price,
                lp.tao_reserve, lp.slippage_1k_tao,
                ls.parabolic_score, ls.flow_score, ls.emission_yield_30d, ls.yield_adjusted_score
            FROM tracked_positions tp
            LEFT JOIN subnets s ON s.netuid = tp.netuid
            LEFT JOIN latest_pool lp ON lp.netuid = tp.netuid
            LEFT JOIN latest_score ls ON ls.netuid = tp.netuid
            WHERE tp.status = 'Open'
            ORDER BY tp.entry_date DESC, tp.netuid, tp.strategy
        """)
    ).mappings().all())


def _positions_from_rows(rows: list[dict[str, Any]], as_of: date | None = None) -> list[dict[str, Any]]:
    as_of = as_of or date.today()
    positions: list[dict[str, Any]] = []
    for row in rows:
        profile = strategy_profile(str(row["strategy"]))
        size = float(row["size_tao"] or 0)
        entry_price = float(row["entry_price"] or 0)
        current_price = float(row["current_price"]) if row["current_price"] is not None else None
        entry_day = row["entry_date"]
        apy = float(row["emission_yield_30d"]) if row["emission_yield_30d"] is not None else None
        estimated_carry = estimate_staking_carry(size, apy, entry_day, as_of) if row["is_staked"] else 0.0
        actual_rewards = float(row["staking_rewards_tao"] or 0)
        carry = actual_rewards if actual_rewards > 0 else estimated_carry
        attribution = return_attribution(
            size_tao=size,
            entry_price=entry_price,
            current_price=current_price,
            realized_tao=float(row["realized_tao"] or 0),
            remaining_alpha_qty=(
                float(row["remaining_alpha_qty"])
                if row["remaining_alpha_qty"] is not None
                else None
            ),
            staking_carry_tao=carry,
        )
        next_action = "Hold"
        if current_price is None:
            next_action = "Needs Review"
        elif attribution["price_pnl_tao"] < -0.2 * size:
            next_action = "Exit Watch"
        recommendation = staking_recommendation(apy, next_action)
        held_days = max(0, (as_of - entry_day).days)
        positions.append({
            "id": int(row["id"]),
            "netuid": int(row["netuid"]),
            "name": row["name"],
            "strategy": profile,
            "source": row["source"],
            "entry_date": str(row["entry_date"]),
            "held_days": held_days,
            "entry_price": entry_price,
            "current_price": current_price,
            "size_tao": size,
            "current_value_tao": _round(attribution["current_value_tao"], 4),
            "realized_pnl_tao": _round(attribution["realized_pnl_tao"], 4),
            "unrealized_pnl_tao": _round(attribution["unrealized_pnl_tao"], 4),
            "price_pnl_tao": _round(attribution["price_pnl_tao"], 4),
            "staking_carry_tao": _round(attribution["staking_carry_tao"], 4),
            "total_pnl_tao": _round(attribution["total_pnl_tao"], 4),
            "return_pct": _round((attribution["total_pnl_tao"] / size * 100) if size else None, 2),
            "partial_take_profit": bool(row["partial_take_profit"]),
            "partial_take_profit_date": str(row["partial_take_profit_date"]) if row["partial_take_profit_date"] else None,
            "exit_rule": profile["exit_rule"],
            "invalidation": profile["invalidation"],
            "staking_status": "staked" if row["is_staked"] else "not_staked",
            "staking_validator": row["validator_hotkey"],
            "stake_date": str(row["stake_date"]) if row["stake_date"] else None,
            "unstake_date": str(row["unstake_date"]) if row["unstake_date"] else None,
            "staking_apy_30d_pct": _round(apy, 2),
            "staking_recommendation": recommendation,
            "yield_earned_tao": _round(carry, 4),
            "staking_rewards_tao": _round(actual_rewards, 4),
            "fees_tao": _round(float(row["fees_tao"] or 0), 4),
            "notes": row["notes"],
            "next_action": next_action,
            "risk": {
                "tao_reserve": _round(float(row["tao_reserve"]), 2) if row["tao_reserve"] is not None else None,
                "slippage_1k_tao": _round(float(row["slippage_1k_tao"]), 4) if row["slippage_1k_tao"] is not None else None,
                "parabolic_score": _round(float(row["parabolic_score"]), 2) if row["parabolic_score"] is not None else None,
                "flow_score": _round(float(row["flow_score"]), 2) if row["flow_score"] is not None else None,
            },
        })
    return positions


def _open_position_keys(session) -> set[tuple[str, int]]:
    _ensure_tracked_tables(session)
    rows = session.execute(
        text("SELECT strategy, netuid FROM tracked_positions WHERE status = 'Open'")
    ).mappings().all()
    return {(str(row["strategy"]), int(row["netuid"])) for row in rows}


def _risk_summary_from(session, positions: list[dict[str, Any]], blocked_signals: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    gross = sum(float(p["size_tao"] or 0) for p in positions)
    by_subnet: dict[int, float] = defaultdict(float)
    by_strategy: dict[str, float] = defaultdict(float)
    for position in positions:
        by_subnet[int(position["netuid"])] += float(position["size_tao"] or 0)
        by_strategy[str(position["strategy"]["code"])] += float(position["size_tao"] or 0)

    all_metrics = calculate_robustness("All", _trade_rows(session))
    largest_winner_dependence = all_metrics.top1_share_pct
    concentration_pct = (max(by_subnet.values()) / gross * 100) if by_subnet and gross else 0.0
    liquidity_warnings_by_netuid: dict[int, dict[str, Any]] = {}
    for position in positions:
        risk = position["risk"]
        thin_or_slippy = (
            risk["tao_reserve"] is not None and risk["tao_reserve"] < 3_000
        ) or (
            risk["slippage_1k_tao"] is not None and risk["slippage_1k_tao"] > 0.02
        )
        if thin_or_slippy and int(position["netuid"]) not in liquidity_warnings_by_netuid:
            liquidity_warnings_by_netuid[int(position["netuid"])] = {
                "netuid": position["netuid"],
                "name": position["name"],
                "message": "Thin reserve or high slippage; trim/exit may move price.",
                "tao_reserve": risk["tao_reserve"],
                "slippage_1k_tao": risk["slippage_1k_tao"],
            }

    largest_winner = max(positions, key=lambda p: float(p["total_pnl_tao"] or 0), default=None)
    largest_loser = min(positions, key=lambda p: float(p["total_pnl_tao"] or 0), default=None)
    return {
        "gross_exposure_tao": _round(gross, 4),
        "available_new_tao": _round(default_risk_limits().max_new_tao, 4),
        "available_total_open_tao": _round(max(0.0, default_risk_limits().max_total_open_tao - gross), 4),
        "limits": {
            "max_new_tao": default_risk_limits().max_new_tao,
            "max_total_open_tao": default_risk_limits().max_total_open_tao,
            "max_new_positions": default_risk_limits().max_new_positions,
            "max_per_subnet_exposure_tao": _round(max(by_subnet.values()) if by_subnet else 0.0, 4),
            "max_strategy_exposure_tao": _round(max(by_strategy.values()) if by_strategy else 0.0, 4),
        },
        "concentration_pct": _round(concentration_pct, 2),
        "largest_winner_dependence_pct": _round(largest_winner_dependence, 2),
        "would_lose_without_top_trade": all_metrics.pnl_ex_top1_tao < 0,
        "pnl_ex_top_trade_tao": _round(all_metrics.pnl_ex_top1_tao, 4),
        "largest_winner": largest_winner,
        "largest_loser": largest_loser,
        "drawdown_tao": _round(sum(float(p["total_pnl_tao"] or 0) for p in positions if float(p["total_pnl_tao"] or 0) < 0), 4),
        "blocked_signals": blocked_signals or [],
        "liquidity_warnings": list(liquidity_warnings_by_netuid.values()),
    }


def _signal_queue(session, report=None) -> dict[str, Any]:
    _ensure_tracked_tables(session)
    scorecards = {row["strategy"]["code"]: row for row in _strategy_scorecards(session)}
    yields = {
        int(row["netuid"]): float(row["emission_yield_30d"])
        for row in session.execute(
            text("""
                SELECT DISTINCT ON (netuid) netuid, emission_yield_30d
                FROM subnet_scores
                WHERE emission_yield_30d IS NOT NULL
                ORDER BY netuid, block_number DESC
            """)
        ).mappings().all()
    }
    buckets = {
        "New Buy": [],
        "Already Owned": [],
        "Exit Watch": [],
        "Blocked by Risk": [],
        "Needs Review": [],
    }
    open_keys = _open_position_keys(session)
    limits = default_risk_limits()
    open_tao = sum(float(row["size_tao"] or 0) for row in session.execute(
        text("SELECT size_tao FROM tracked_positions WHERE status = 'Open'")
    ).mappings().all())
    projected_new_tao = 0.0
    projected_new_positions = 0

    for signal in load_promoted_scanner_signals(session):
        labels = signal.insert_signals or signal.signals
        for label in labels:
            strategy = DB_STRATEGY[label]
            size_tao = POSITION_SIZE_TAO[strategy]
            profile = strategy_profile(strategy)
            already_owned = (strategy, signal.netuid) in open_keys
            reasons: list[str] = []
            if not already_owned:
                if projected_new_tao + size_tao > limits.max_new_tao:
                    reasons.append(f"new trade budget {limits.max_new_tao:.2f} TAO")
                if open_tao + projected_new_tao + size_tao > limits.max_total_open_tao:
                    reasons.append(f"open exposure cap {limits.max_total_open_tao:.2f} TAO")
                if projected_new_positions + 1 > limits.max_new_positions:
                    reasons.append(f"new trade count cap {limits.max_new_positions}")
            risk_status = "blocked" if reasons else "clear"
            risk_reason = ", ".join(reasons) if reasons else None
            if already_owned:
                bucket = "Already Owned"
            elif reasons:
                bucket = "Blocked by Risk"
            else:
                bucket = "New Buy"
                projected_new_tao += size_tao
                projected_new_positions += 1
            quality = scorecards.get(profile["code"])
            apy = yields.get(signal.netuid)
            expected_risk = size_tao * 0.25

            item = {
                "netuid": signal.netuid,
                "name": signal.name,
                "strategy": profile,
                "action_bucket": bucket,
                "position_size_tao": size_tao,
                "expected_risk_tao": _round(expected_risk, 4),
                "entry_price": signal.price,
                "risk_status": risk_status,
                "risk_reason": risk_reason,
                "approval_required": bucket == "New Buy",
                "thesis": profile["thesis"],
                "trigger": profile["trigger"],
                "invalidation": profile["invalidation"],
                "staking_yield_impact": {
                    "apy_30d_pct": _round(apy, 2),
                    "recommendation": staking_recommendation(apy, "Hold"),
                },
                "historical_strategy_quality": quality,
                "features": {
                    "pchg7": _round(signal.pchg7, 2),
                    "rchg7": _round(signal.rchg7, 2),
                    "range30": _round(signal.range30, 2),
                    "price_pct_of_floor": _round(signal.price_pct_of_ath, 2),
                    "parabolic_score": _round(signal.parabolic_score, 2),
                    "flow_score": _round(signal.flow_score, 2),
                    "score_slope": _round(signal.score_slope, 4),
                    "days_active": signal.days_active,
                },
            }
            buckets[bucket].append(item)

    return {
        "summary": {
            "total": sum(len(rows) for rows in buckets.values()),
            "new_buy": len(buckets["New Buy"]),
            "already_owned": len(buckets["Already Owned"]),
            "risk_blocked": len(buckets["Blocked by Risk"]),
            "required_tao": _round(sum(float(row["position_size_tao"]) for row in buckets["New Buy"]), 4),
            "risk_passed": len(buckets["Blocked by Risk"]) == 0,
        },
        "buckets": buckets,
    }


@router.get("/positions/current")
def current_positions() -> dict[str, Any]:
    with get_session() as session:
        positions = _positions_from_rows(_open_position_rows(session))
    return {
        "total": len(positions),
        "positions": positions,
    }


@router.post("/positions/manual")
def create_manual_position(body: ManualTradeCreate) -> dict[str, Any]:
    if body.entry_price <= 0:
        raise HTTPException(status_code=400, detail="entry_price must be greater than 0")
    if body.size_tao <= 0:
        raise HTTPException(status_code=400, detail="size_tao must be greater than 0")
    if body.alpha_qty <= 0:
        raise HTTPException(status_code=400, detail="alpha_qty must be greater than 0")

    with get_session() as session:
        _ensure_tracked_tables(session)
        trade_id = session.execute(
            text("""
                INSERT INTO tracked_positions (
                    netuid, strategy, source, status, entry_date, entry_price,
                    size_tao, alpha_qty, remaining_alpha_qty, notes
                )
                VALUES (
                    :netuid, :strategy, :source, 'Open', :entry_date, :entry_price,
                    :size_tao, :alpha_qty, :alpha_qty, :notes
                )
                RETURNING id
            """),
            {
                "netuid": body.netuid,
                "strategy": body.strategy.strip() or "manual",
                "source": body.source.strip() or "manual",
                "entry_date": body.entry_date,
                "entry_price": body.entry_price,
                "size_tao": body.size_tao,
                "alpha_qty": body.alpha_qty,
                "notes": body.notes,
            },
        ).scalar_one()
        session.execute(
            text("""
                INSERT INTO tracked_position_events (
                    position_id, event_type, event_date, price, alpha_qty, tao_amount, notes
                )
                VALUES (:id, 'buy', :event_date, :price, :alpha_qty, :tao_amount, :notes)
            """),
            {
                "id": trade_id,
                "event_date": body.entry_date,
                "price": body.entry_price,
                "alpha_qty": body.alpha_qty,
                "tao_amount": body.size_tao,
                "notes": body.notes,
            },
        )
    return {"id": int(trade_id), "status": "Open", "message": "Trade added to tracked portfolio."}


@router.post("/positions/manual/{position_id}/update")
def update_manual_position(position_id: int, body: ManualTradeUpdate) -> dict[str, Any]:
    action = body.action.strip().lower().replace(" ", "_")
    if action not in {"partial_sell", "exit"}:
        raise HTTPException(status_code=400, detail="action must be partial_sell or exit")
    if (body.tao_amount or 0) < 0 or (body.alpha_qty or 0) < 0:
        raise HTTPException(status_code=400, detail="amounts cannot be negative")

    with get_session() as session:
        _ensure_tracked_tables(session)
        row = session.execute(
            text("SELECT * FROM tracked_positions WHERE id = :id FOR UPDATE"),
            {"id": position_id},
        ).mappings().first()
        if row is None:
            raise HTTPException(status_code=404, detail="tracked position not found")
        if row["status"] != "Open":
            raise HTTPException(status_code=400, detail="only open positions can be updated")

        sold_alpha = float(body.alpha_qty or 0)
        proceeds = float(body.tao_amount or 0)
        fees = float(body.fees_tao or 0)
        remaining = max(0.0, float(row["remaining_alpha_qty"] or 0) - sold_alpha)
        realized = float(row["realized_tao"] or 0) + proceeds
        total_fees = float(row["fees_tao"] or 0) + fees
        status = "Closed" if action == "exit" or remaining <= 0 else "Open"

        session.execute(
            text("""
                UPDATE tracked_positions
                SET remaining_alpha_qty = :remaining,
                    realized_tao = :realized,
                    fees_tao = :fees,
                    status = :status,
                    exit_date = CASE WHEN :status = 'Closed' THEN :event_date ELSE exit_date END,
                    exit_price = CASE WHEN :status = 'Closed' THEN :price ELSE exit_price END,
                    exit_reason = CASE WHEN :status = 'Closed' THEN :reason ELSE exit_reason END,
                    partial_take_profit = CASE WHEN :status = 'Open' THEN TRUE ELSE partial_take_profit END,
                    partial_take_profit_date = CASE WHEN :status = 'Open' THEN :event_date ELSE partial_take_profit_date END,
                    partial_take_profit_price = CASE WHEN :status = 'Open' THEN :price ELSE partial_take_profit_price END,
                    updated_at = NOW()
                WHERE id = :id
            """),
            {
                "id": position_id,
                "remaining": remaining,
                "realized": realized,
                "fees": total_fees,
                "status": status,
                "event_date": body.event_date,
                "price": body.price,
                "reason": body.reason,
            },
        )
        session.execute(
            text("""
                INSERT INTO tracked_position_events (
                    position_id, event_type, event_date, price, alpha_qty,
                    tao_amount, fees_tao, reason, notes
                )
                VALUES (
                    :id, :event_type, :event_date, :price, :alpha_qty,
                    :tao_amount, :fees_tao, :reason, :notes
                )
            """),
            {
                "id": position_id,
                "event_type": action,
                "event_date": body.event_date,
                "price": body.price,
                "alpha_qty": sold_alpha,
                "tao_amount": proceeds,
                "fees_tao": fees,
                "reason": body.reason,
                "notes": body.notes,
            },
        )
    return {"id": position_id, "status": status, "message": "Position updated."}


@router.post("/positions/manual/{position_id}/staking")
def update_manual_staking(position_id: int, body: ManualStakingUpdate) -> dict[str, Any]:
    with get_session() as session:
        _ensure_tracked_tables(session)
        row = session.execute(
            text("SELECT id FROM tracked_positions WHERE id = :id FOR UPDATE"),
            {"id": position_id},
        ).first()
        if row is None:
            raise HTTPException(status_code=404, detail="tracked position not found")
        event_type = "stake" if body.is_staked else "unstake"
        event_date = body.stake_date or body.unstake_date or date.today()
        session.execute(
            text("""
                UPDATE tracked_positions
                SET is_staked = :is_staked,
                    validator_hotkey = :validator_hotkey,
                    stake_date = COALESCE(:stake_date, stake_date),
                    unstake_date = :unstake_date,
                    staking_rewards_tao = :rewards,
                    staking_notes = :notes,
                    updated_at = NOW()
                WHERE id = :id
            """),
            {
                "id": position_id,
                "is_staked": body.is_staked,
                "validator_hotkey": body.validator_hotkey,
                "stake_date": body.stake_date,
                "unstake_date": body.unstake_date,
                "rewards": body.rewards_tao,
                "notes": body.notes,
            },
        )
        session.execute(
            text("""
                INSERT INTO tracked_position_events (
                    position_id, event_type, event_date, tao_amount, notes
                )
                VALUES (:id, :event_type, :event_date, :rewards, :notes)
            """),
            {
                "id": position_id,
                "event_type": event_type,
                "event_date": event_date,
                "rewards": body.rewards_tao,
                "notes": body.notes,
            },
        )
    return {"id": position_id, "status": "staked" if body.is_staked else "not_staked", "message": "Staking record updated."}


@router.get("/risk/summary")
def risk_summary() -> dict[str, Any]:
    with get_session() as session:
        positions = _positions_from_rows(_open_position_rows(session))
        queue = _signal_queue(session)
        summary = _risk_summary_from(session, positions, queue["buckets"]["Blocked by Risk"])
    return summary


@router.get("/signals/queue")
def signals_queue() -> dict[str, Any]:
    with get_session() as session:
        queue = _signal_queue(session)
    return queue


@router.get("/staking/carry")
def staking_carry() -> dict[str, Any]:
    with get_session() as session:
        positions = _positions_from_rows(_open_position_rows(session))
    by_recommendation: dict[str, int] = defaultdict(int)
    for position in positions:
        by_recommendation[position["staking_recommendation"]] += 1
    return {
        "summary": {
            "open_positions": len(positions),
            "estimated_carry_tao": _round(sum(float(p["staking_carry_tao"] or 0) for p in positions), 4),
            "realized_carry_tao": _round(sum(float(p["staking_rewards_tao"] or 0) for p in positions), 4),
            "tracking_mode": "recommendation_only",
            "by_recommendation": dict(by_recommendation),
        },
        "positions": positions,
    }


@router.get("/research/strategy-lab")
def strategy_lab() -> dict[str, Any]:
    with get_session() as session:
        scorecards = _strategy_scorecards(session)
    return {
        "scorecards": scorecards,
        "robustness_focus": {
            "top_winner_dependence": "Promoted strategies must remain profitable after removing the largest winner.",
            "scenarios": ["current", "no-c1", "core-only", "robust-v1", "ex-top-winner"],
        },
        "tao_benchmark": {
            "status": "research_pending",
            "note": "TAO benchmark feed is exposed through /api/v1/tao/overlay; futures/leverage remain paper-only.",
        },
    }


@router.get("/tao/overlay")
def tao_overlay() -> dict[str, Any]:
    return {
        "mode": "paper_research_only",
        "live_futures_execution": False,
        "wallet_execution_enabled": settings.wallet_execution_enabled,
        "benchmark": {
            "status": "data_required",
            "description": "Add a TAO spot/futures time series before attributing subnet P&L to TAO beta versus subnet alpha.",
        },
        "research_tracks": [
            "TAO spot trend filter",
            "Paper futures hedge overlay",
            "Paper leverage only after drawdown and liquidation limits are proven",
        ],
        "risk_controls_required": [
            "Max notional exposure",
            "Liquidation distance",
            "Daily loss stop",
            "Portfolio beta cap",
            "No live execution in this phase",
        ],
    }


@router.get("/fund/cockpit")
def fund_cockpit() -> dict[str, Any]:
    with get_session() as session:
        positions = _positions_from_rows(_open_position_rows(session))
        queue = _signal_queue(session)
        risk = _risk_summary_from(session, positions, queue["buckets"]["Blocked by Risk"])
        strategy_scorecards = _strategy_scorecards(session)

    open_pnl = sum(float(p["total_pnl_tao"] or 0) for p in positions)
    realized_pnl = sum(float(p["realized_pnl_tao"] or 0) for p in positions)
    return {
        "summary": {
            "capital_deployed_tao": _round(sum(float(p["size_tao"] or 0) for p in positions), 4),
            "open_pnl_tao": _round(open_pnl, 4),
            "realized_pnl_tao": _round(realized_pnl, 4),
            "staking_carry_tao": _round(sum(float(p["staking_carry_tao"] or 0) for p in positions), 4),
            "open_positions": len(positions),
            "signals_needing_review": len(queue["buckets"]["Needs Review"]),
            "new_buy_signals": len(queue["buckets"]["New Buy"]),
            "risk_blocked_signals": len(queue["buckets"]["Blocked by Risk"]),
            "wallet_execution_enabled": settings.wallet_execution_enabled,
        },
        "risk": risk,
        "action_queue": queue,
        "top_attribution": {
            "winners": sorted(positions, key=lambda p: float(p["total_pnl_tao"] or 0), reverse=True)[:5],
            "losers": sorted(positions, key=lambda p: float(p["total_pnl_tao"] or 0))[:5],
            "strategy_scorecards": strategy_scorecards,
        },
    }
