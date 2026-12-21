"""Generate robustness reports for the populated backtest trade table.

Usage:
  python -m src.backtest.strategy_robustness_report
  python -m src.backtest.strategy_robustness_report --scenario risk-capped
  python -m src.backtest.strategy_robustness_report --cap-return 50
"""

from __future__ import annotations

import argparse
from sqlalchemy import text

from src.backtest.robustness import (
    Trade,
    calculate_robustness,
)
from src.backtest.scenario_analysis import scenario_trades, strategy_metrics
from src.backtest.scenarios import SCENARIOS
from src.db.connection import get_session


def load_trades() -> list[Trade]:
    sql = text("""
        SELECT strategy, netuid, entry_date, size_tao, COALESCE(pnl, 0) AS pnl_tao, status
        FROM backtest_trades
        ORDER BY entry_date, strategy, netuid
    """)
    with get_session() as session:
        rows = session.execute(sql).mappings().all()
    return [
        Trade(
            strategy=r["strategy"],
            netuid=int(r["netuid"]),
            entry_date=r["entry_date"],
            size_tao=float(r["size_tao"] or 0),
            pnl_tao=float(r["pnl_tao"] or 0),
            status=r["status"],
        )
        for r in rows
    ]


def _fmt(value: float | None, suffix: str = "", digits: int = 2) -> str:
    if value is None:
        return "—"
    if value == float("inf"):
        return "inf"
    return f"{value:.{digits}f}{suffix}"


def print_report(trades: list[Trade], scenario: str, cap_return: float | None) -> None:
    trades = scenario_trades(trades, scenario, cap_return)
    groups = strategy_metrics(trades)

    stack = calculate_robustness("STACK", trades)
    print(f"\nScenario: {scenario}" + (f" | return cap: {cap_return}x" if cap_return else ""))
    print(f"Stack P&L: {_fmt(stack.total_pnl_tao)} TAO | closed {_fmt(stack.closed_pnl_tao)} | open {_fmt(stack.open_pnl_tao)} | ex-top1 {_fmt(stack.pnl_ex_top1_tao)} | ex-top5 {_fmt(stack.pnl_ex_top5_tao)}")
    print()
    print("strategy trades closed open gross pnl closed_pnl win% median% pf top1% ex_top1 ex_top5 core failures")
    for strategy, m in groups.items():
        print(
            f"{strategy:>8} "
            f"{m.trades:>6} {m.closed_trades:>6} {m.open_trades:>4} "
            f"{m.gross_tao:>7.2f} {m.total_pnl_tao:>8.2f} {m.closed_pnl_tao:>10.2f} "
            f"{_fmt(m.win_rate_pct, '%', 1):>6} {_fmt(m.median_return_pct, '%', 1):>8} "
            f"{_fmt(m.profit_factor, '', 2):>6} {_fmt(m.top1_share_pct, '%', 1):>7} "
            f"{m.pnl_ex_top1_tao:>8.2f} {m.pnl_ex_top5_tao:>8.2f} "
            f"{'yes' if m.approved_core else 'no ':>4} "
            f"{','.join(m.gate_failures) or '—'}"
        )


def main() -> None:
    parser = argparse.ArgumentParser(description="Backtest strategy robustness report")
    parser.add_argument(
        "--scenario",
        choices=list(SCENARIOS.keys()),
        default="current",
        help="Sizing scenario to apply before reporting.",
    )
    parser.add_argument("--cap-return", type=float, default=None, help="Optional upside cap in multiples, e.g. 50 means +50x.")
    args = parser.parse_args()
    print_report(load_trades(), args.scenario, args.cap_return)


if __name__ == "__main__":
    main()
