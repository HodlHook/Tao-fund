"""Product-facing fund semantics.

The database keeps compact strategy codes for compatibility. This module is the
translation layer used by API and UI-facing tests so those codes never leak into
operator workflows without a human-readable name and explanation.
"""

from __future__ import annotations

from datetime import date
from typing import Any


STRATEGY_PROFILES: dict[str, dict[str, Any]] = {
    "A": {
        "code": "A",
        "display_name": "Core Momentum",
        "short_name": "Core",
        "thesis": "Subnet with strong quality and flow scores that has confirmed after a quiet base.",
        "trigger": "Parabolic score >= 55, flow score >= 60, reserve under the liquidity cap, and delayed price/reserve confirmation.",
        "invalidation": "Trail stop hit, score deterioration, or smart-money exit pressure.",
        "exit_rule": "Trail-25 stop from peak price.",
        "regime_fit": "Best when flows broaden into high-quality subnets after a flat accumulation period.",
        "typical_holding_time": "Multi-week",
    },
    "N2": {
        "code": "N2",
        "display_name": "Liquidity Breakout",
        "short_name": "Breakout",
        "thesis": "Approved N2 setup: score acceleration with controlled 7-day price expansion.",
        "trigger": "Parabolic and flow scores >= 55/60, positive score slope, 7-day price move between 5% and 50%, and 30-day move <= 50%.",
        "invalidation": "Score drops below 45, momentum overextends, or Trail-25/V4 tightened stop is hit.",
        "exit_rule": "Trail-25 stop; tighten to Trail-15 after weak weekly score checkpoints.",
        "regime_fit": "Best when capital rotates quickly into liquid subnets without full parabolic exhaustion.",
        "typical_holding_time": "Days to weeks",
    },
    "B": {
        "code": "N2",
        "display_name": "Liquidity Breakout",
        "short_name": "Breakout",
        "thesis": "Approved N2 setup: score acceleration with controlled 7-day price expansion.",
        "trigger": "Parabolic and flow scores >= 55/60, positive score slope, 7-day price move between 5% and 50%, and 30-day move <= 50%.",
        "invalidation": "Score drops below 45, momentum overextends, or Trail-25/V4 tightened stop is hit.",
        "exit_rule": "Trail-25 stop; tighten to Trail-15 after weak weekly score checkpoints.",
        "regime_fit": "Best when capital rotates quickly into liquid subnets without full parabolic exhaustion.",
        "typical_holding_time": "Days to weeks",
    },
    "C": {
        "code": "C",
        "display_name": "Floor Revival",
        "short_name": "Revival",
        "thesis": "Small-pool subnet recovering from a low-volatility floor with reserve confirmation.",
        "trigger": "Observed 7-day price >= 8%, reserve growth >= 5%, tight 30-day range, and small reserve base.",
        "invalidation": "Break back below the revival range or Trail-25 stop.",
        "exit_rule": "Trail-25 stop from peak price.",
        "regime_fit": "Best in early rotations where neglected subnets begin attracting liquidity.",
        "typical_holding_time": "Short swing",
    },
    "C1": {
        "code": "C1",
        "display_name": "Continuation Pullback",
        "short_name": "Pullback",
        "thesis": "Higher-liquidity continuation after a controlled pullback to an EMA floor.",
        "trigger": "Price near EMA floor, observed 7-day price/reserve confirmation, tight 30-day range, and reserve below cap.",
        "invalidation": "Floor fails, reserve support fades, or trailing stop is hit.",
        "exit_rule": "50% partial take-profit at +25x profit multiple, then Trail-25 on the remainder.",
        "regime_fit": "Best when a strong subnet cools off without losing reserve support.",
        "typical_holding_time": "Swing to trend",
    },
}


def strategy_profile(strategy: str | None) -> dict[str, Any]:
    key = (strategy or "").upper()
    profile = STRATEGY_PROFILES.get(key)
    if profile is None:
        return {
            "code": key or "unknown",
            "display_name": "Unclassified Strategy",
            "short_name": "Unclassified",
            "thesis": "Strategy metadata has not been mapped yet.",
            "trigger": "Review source signal before approval.",
            "invalidation": "Manual review required.",
            "exit_rule": "Manual review required.",
            "regime_fit": "Unknown.",
            "typical_holding_time": "Unknown",
        }
    return dict(profile)


def return_attribution(
    *,
    size_tao: float,
    entry_price: float,
    current_price: float | None,
    realized_tao: float | None = None,
    remaining_alpha_qty: float | None = None,
    staking_carry_tao: float = 0.0,
) -> dict[str, float]:
    """Attribute an open position into realized, unrealized, carry, and total P&L."""
    size = float(size_tao or 0.0)
    entry = float(entry_price or 0.0)
    realized_value = float(realized_tao or 0.0)
    remaining_qty = (
        float(remaining_alpha_qty)
        if remaining_alpha_qty is not None and remaining_alpha_qty >= 0
        else (size / entry if entry > 0 else 0.0)
    )
    initial_qty = size / entry if entry > 0 else 0.0
    sold_qty = max(0.0, initial_qty - remaining_qty)
    sold_cost_basis = sold_qty * entry
    remaining_cost_basis = remaining_qty * entry
    mark_value = remaining_qty * float(current_price) if current_price is not None else remaining_cost_basis

    realized_pnl = realized_value - sold_cost_basis
    unrealized_pnl = mark_value - remaining_cost_basis
    price_pnl = realized_pnl + unrealized_pnl
    carry = float(staking_carry_tao or 0.0)
    total_pnl = price_pnl + carry

    return {
        "current_value_tao": realized_value + mark_value,
        "realized_pnl_tao": realized_pnl,
        "unrealized_pnl_tao": unrealized_pnl,
        "price_pnl_tao": price_pnl,
        "staking_carry_tao": carry,
        "total_pnl_tao": total_pnl,
    }


def estimate_staking_carry(size_tao: float, apy_pct: float | None, entry_date: date, as_of: date) -> float:
    if apy_pct is None or apy_pct <= 0:
        return 0.0
    held_days = max(0, (as_of - entry_date).days)
    return float(size_tao or 0.0) * (float(apy_pct) / 100.0) * held_days / 365.0


def staking_recommendation(apy_pct: float | None, next_action: str) -> str:
    apy = float(apy_pct or 0.0)
    if next_action in {"Trim/Exit", "Exit Watch", "Risk Blocked", "Blocked by Risk"}:
        return "Unstake Before Exit"
    if apy >= 50:
        return "Keep Staked"
    if apy >= 15:
        return "Stake"
    return "Do Not Stake"
