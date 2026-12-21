"""Promotion guard for candidate backtest stacks.

This turns strategy research into a repeatable pass/fail check. A candidate
should not be promoted just because raw P&L is high; it must keep enough P&L
versus baseline and all included strategy sleeves must pass robustness gates.
"""

from __future__ import annotations

import argparse
import json
import math
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from src.backtest.robustness import StrategyRobustness, Trade, calculate_robustness
from src.backtest.scenario_analysis import scenario_trades, strategy_metrics
from src.backtest.scenarios import SCENARIOS
from src.backtest.strategy_robustness_report import load_trades

DEFAULT_OUTPUT = Path("data/backtest/promotion_guard_robust_v1.json")


@dataclass(frozen=True)
class ScenarioEvaluation:
    scenario: str
    stack: StrategyRobustness
    strategies: dict[str, StrategyRobustness]


@dataclass(frozen=True)
class PromotionEvaluation:
    baseline: ScenarioEvaluation
    candidate: ScenarioEvaluation
    min_pnl_retention: float
    passed: bool
    failures: tuple[str, ...]


def evaluate_scenario(
    trades: list[Trade],
    scenario: str,
    cap_return: float | None = None,
    closed_only: bool = False,
) -> ScenarioEvaluation:
    rows = scenario_trades(trades, scenario, cap_return=cap_return, closed_only=closed_only)
    return ScenarioEvaluation(
        scenario=scenario,
        stack=calculate_robustness("STACK", rows),
        strategies=strategy_metrics(rows),
    )


def evaluate_promotion(
    trades: list[Trade],
    baseline: str = "current",
    candidate: str = "robust-v1",
    min_pnl_retention: float = 0.75,
    cap_return: float | None = None,
    closed_only: bool = False,
) -> PromotionEvaluation:
    baseline_eval = evaluate_scenario(trades, baseline, cap_return=cap_return, closed_only=closed_only)
    candidate_eval = evaluate_scenario(trades, candidate, cap_return=cap_return, closed_only=closed_only)

    failures: list[str] = []
    if candidate_eval.stack.total_pnl_tao <= 0:
        failures.append("candidate_total_pnl<=0")
    if candidate_eval.stack.pnl_ex_top1_tao <= 0:
        failures.append("candidate_ex_top1_pnl<=0")
    if baseline_eval.stack.total_pnl_tao > 0:
        retention = candidate_eval.stack.total_pnl_tao / baseline_eval.stack.total_pnl_tao
        if retention < min_pnl_retention:
            failures.append(f"pnl_retention<{min_pnl_retention:.2f}")
    for strategy, metrics in candidate_eval.strategies.items():
        if not metrics.approved_core:
            failures.append(f"{strategy}:not_core")

    return PromotionEvaluation(
        baseline=baseline_eval,
        candidate=candidate_eval,
        min_pnl_retention=min_pnl_retention,
        passed=not failures,
        failures=tuple(failures),
    )


def _safe_number(value: float | None) -> float | None | str:
    if value is None:
        return None
    if isinstance(value, float) and math.isinf(value):
        return "inf"
    return value


def _metrics_dict(metrics: StrategyRobustness) -> dict[str, Any]:
    data = asdict(metrics)
    return {key: _safe_number(value) for key, value in data.items()}


def _scenario_dict(evaluation: ScenarioEvaluation) -> dict[str, Any]:
    return {
        "scenario": evaluation.scenario,
        "stack": _metrics_dict(evaluation.stack),
        "strategies": {
            strategy: _metrics_dict(metrics)
            for strategy, metrics in evaluation.strategies.items()
        },
    }


def to_dict(evaluation: PromotionEvaluation) -> dict[str, Any]:
    return {
        "baseline": _scenario_dict(evaluation.baseline),
        "candidate": _scenario_dict(evaluation.candidate),
        "min_pnl_retention": evaluation.min_pnl_retention,
        "passed": evaluation.passed,
        "failures": list(evaluation.failures),
    }


def _fmt(value: float | None, digits: int = 2) -> str:
    if value is None:
        return "-"
    return f"{value:.{digits}f}"


def print_evaluation(evaluation: PromotionEvaluation) -> None:
    base = evaluation.baseline.stack
    cand = evaluation.candidate.stack
    retention = cand.total_pnl_tao / base.total_pnl_tao if base.total_pnl_tao else None
    print("\nPROMOTION GUARD")
    print(f"baseline:  {evaluation.baseline.scenario:<10} pnl {base.total_pnl_tao:+.2f} ex-top1 {base.pnl_ex_top1_tao:+.2f}")
    print(
        f"candidate: {evaluation.candidate.scenario:<10} pnl {cand.total_pnl_tao:+.2f} "
        f"ex-top1 {cand.pnl_ex_top1_tao:+.2f} retention {_fmt(retention, 3)}"
    )
    print(f"status:    {'PASS' if evaluation.passed else 'FAIL'}")
    if evaluation.failures:
        print(f"failures:  {', '.join(evaluation.failures)}")
    print()
    print("strategy trades pnl median% pf top1% core failures")
    for strategy, metrics in evaluation.candidate.strategies.items():
        print(
            f"{strategy:>8} {metrics.trades:>6} {metrics.total_pnl_tao:>+8.2f} "
            f"{_fmt(metrics.median_return_pct, 1):>7} {_fmt(metrics.profit_factor, 2):>5} "
            f"{_fmt(metrics.top1_share_pct, 1):>6} "
            f"{'yes' if metrics.approved_core else 'no ':>4} "
            f"{','.join(metrics.gate_failures) or '-'}"
        )


def main() -> None:
    parser = argparse.ArgumentParser(description="Pass/fail guard before promoting a backtest scenario")
    parser.add_argument("--baseline", choices=list(SCENARIOS.keys()), default="current")
    parser.add_argument("--candidate", choices=list(SCENARIOS.keys()), default="robust-v1")
    parser.add_argument("--min-pnl-retention", type=float, default=0.75)
    parser.add_argument("--cap-return", type=float, default=None)
    parser.add_argument("--closed-only", action="store_true")
    parser.add_argument("--output-json", default=str(DEFAULT_OUTPUT))
    parser.add_argument("--no-fail", action="store_true", help="Always exit 0, even if the guard fails.")
    args = parser.parse_args()

    evaluation = evaluate_promotion(
        load_trades(),
        baseline=args.baseline,
        candidate=args.candidate,
        min_pnl_retention=args.min_pnl_retention,
        cap_return=args.cap_return,
        closed_only=args.closed_only,
    )
    print_evaluation(evaluation)

    output = Path(args.output_json)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(to_dict(evaluation), indent=2, sort_keys=True) + "\n")
    print(f"\nSaved promotion guard report to {output}")
    if not evaluation.passed and not args.no_fail:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
