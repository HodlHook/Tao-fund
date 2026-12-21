"""Shared scenario analysis helpers for backtest reports."""

from __future__ import annotations

from collections import defaultdict

from src.backtest.robustness import StrategyRobustness, Trade, calculate_robustness
from src.backtest.scenarios import SCENARIOS, apply_scenario
from src.backtest.strategy_filter_lab import N2_V3_FILTER, filtered_trade_keys, trade_key


def apply_entry_filters_for_scenario(trades: list[Trade], scenario: str) -> list[Trade]:
    scenario_def = SCENARIOS[scenario]
    if scenario_def.n2_filter != "v3":
        return trades
    allowed = filtered_trade_keys("N2", N2_V3_FILTER)
    return [t for t in trades if t.strategy != "N2" or trade_key(t) in allowed]


def scenario_trades(
    trades: list[Trade],
    scenario: str,
    cap_return: float | None = None,
    closed_only: bool = False,
) -> list[Trade]:
    filtered = apply_entry_filters_for_scenario(trades, scenario)
    return apply_scenario(filtered, scenario, cap_return=cap_return, closed_only=closed_only)


def strategy_metrics(trades: list[Trade]) -> dict[str, StrategyRobustness]:
    groups: dict[str, list[Trade]] = defaultdict(list)
    for trade in trades:
        groups[trade.strategy].append(trade)
    return {strategy: calculate_robustness(strategy, rows) for strategy, rows in sorted(groups.items())}
