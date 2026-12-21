"""Portfolio scenario transforms for approved backtest trades."""

from __future__ import annotations

from dataclasses import dataclass, field

from src.backtest.robustness import Trade, apply_partial_take_profit, cap_trade_returns


@dataclass(frozen=True)
class TakeProfitRule:
    take_profit_return: float
    take_fraction: float


@dataclass(frozen=True)
class Scenario:
    key: str
    label: str
    sizing: dict[str, float]
    description: str
    n2_filter: str | None = None
    take_profit: dict[str, TakeProfitRule] = field(default_factory=dict)
    return_caps: dict[str, float] = field(default_factory=dict)


SCENARIOS: dict[str, Scenario] = {
    "current": Scenario(
        key="current",
        label="Current",
        sizing={"A": 1.0, "N2": 0.5, "C": 0.5, "C1": 0.5},
        description="Promoted approved stack: A 1.0, N2-v3 0.5, C 0.5, C1 0.5 with generated take-profit.",
    ),
    "risk-capped": Scenario(
        key="risk-capped",
        label="Risk capped",
        sizing={"A": 1.0, "N2": 0.25, "C": 0.5, "C1": 0.25},
        description="Core-heavy sizing: A 1.0, C 0.5, N2 0.25, C1 0.25.",
    ),
    "core-only": Scenario(
        key="core-only",
        label="Core only",
        sizing={"A": 1.0, "C": 0.5},
        description="Only strategies that currently pass robustness gates.",
    ),
    "no-c1": Scenario(
        key="no-c1",
        label="No C1",
        sizing={"A": 1.0, "N2": 0.5, "C": 0.25},
        description="Current stack excluding the C1 moonshot sleeve.",
    ),
    "no-n2": Scenario(
        key="no-n2",
        label="No N2",
        sizing={"A": 1.0, "C": 0.25, "C1": 0.5},
        description="Current stack excluding N2 because its median trade is negative.",
    ),
    "equal-0.5": Scenario(
        key="equal-0.5",
        label="Equal 0.5",
        sizing={"A": 0.5, "N2": 0.5, "C": 0.5, "C1": 0.5},
        description="Every strategy gets 0.5 TAO per trade.",
    ),
    "equal-1.0": Scenario(
        key="equal-1.0",
        label="Equal 1.0",
        sizing={"A": 1.0, "N2": 1.0, "C": 1.0, "C1": 1.0},
        description="Every strategy gets 1.0 TAO per trade.",
    ),
    "robust-v1": Scenario(
        key="robust-v1",
        label="Robust v1",
        sizing={"A": 1.0, "N2": 0.5, "C": 0.5, "C1": 0.5},
        description=(
            "Promoted robust stack. N2-v3 and C1 partial take-profit are generated "
            "into the trade table, not applied as an overlay."
        ),
    ),
}


def transform_trade(trade: Trade, scenario: Scenario, cap_return: float | None = None) -> Trade:
    target_size = scenario.sizing.get(trade.strategy, trade.size_tao)
    realized_return = trade.pnl_tao / trade.size_tao if trade.size_tao else 0.0
    transformed = Trade(
        strategy=trade.strategy,
        netuid=trade.netuid,
        entry_date=trade.entry_date,
        size_tao=target_size,
        pnl_tao=realized_return * target_size,
        status=trade.status,
    )

    rule = scenario.take_profit.get(trade.strategy)
    if rule is not None:
        transformed = apply_partial_take_profit(
            transformed,
            take_profit_return=rule.take_profit_return,
            take_fraction=rule.take_fraction,
        )

    strategy_cap = scenario.return_caps.get(trade.strategy)
    effective_cap = strategy_cap if strategy_cap is not None else cap_return
    if strategy_cap is not None and cap_return is not None:
        effective_cap = min(strategy_cap, cap_return)
    if effective_cap is not None:
        transformed = cap_trade_returns([transformed], effective_cap)[0]
    return transformed


def apply_scenario(
    trades: list[Trade],
    scenario_key: str = "current",
    cap_return: float | None = None,
    closed_only: bool = False,
) -> list[Trade]:
    if scenario_key not in SCENARIOS:
        valid = ", ".join(sorted(SCENARIOS))
        raise ValueError(f"Unknown scenario '{scenario_key}'. Valid scenarios: {valid}")

    scenario = SCENARIOS[scenario_key]
    selected = [t for t in trades if t.strategy in scenario.sizing]
    if closed_only:
        selected = [t for t in selected if t.status.lower() == "closed"]

    return [transform_trade(t, scenario, cap_return) for t in selected]
