from __future__ import annotations

import unittest
from datetime import date

from src.backtest.robustness import (
    ApprovalGate,
    Trade,
    apply_partial_take_profit,
    calculate_robustness,
    cap_trade_returns,
    scale_trades,
)


class RobustnessTests(unittest.TestCase):
    def test_return_pct_uses_pnl_over_size(self) -> None:
        trade = Trade("C1", 96, date(2025, 10, 9), 0.5, 601.64500465, "Open")
        self.assertAlmostEqual(trade.return_pct or 0, 120329.00093, places=5)

    def test_outlier_concentration_fails_core_gate(self) -> None:
        trades = [
            Trade("C1", 96, date(2025, 10, 9), 0.5, 601.0, "Open"),
            Trade("C1", 1, date(2025, 10, 10), 0.5, -0.1, "Closed"),
            Trade("C1", 2, date(2025, 10, 11), 0.5, 0.2, "Closed"),
            Trade("C1", 3, date(2025, 10, 12), 0.5, 0.1, "Closed"),
        ]
        metrics = calculate_robustness(
            "C1",
            trades,
            ApprovalGate(min_trades=1, min_profit_factor=1.0, allow_negative_median=True),
        )
        self.assertFalse(metrics.approved_core)
        self.assertIn("top1_share>40%", metrics.gate_failures)
        self.assertAlmostEqual(metrics.pnl_ex_top1_tao, 0.2)

    def test_closed_and_open_pnl_are_separated(self) -> None:
        metrics = calculate_robustness("A", [
            Trade("A", 1, date(2025, 1, 1), 1.0, 1.2, "Closed"),
            Trade("A", 2, date(2025, 1, 8), 1.0, -0.2, "Closed"),
            Trade("A", 3, date(2025, 1, 15), 1.0, 3.0, "Open"),
        ], ApprovalGate(min_trades=1, min_profit_factor=1.0, allow_negative_median=True))
        self.assertEqual(metrics.closed_trades, 2)
        self.assertEqual(metrics.open_trades, 1)
        self.assertAlmostEqual(metrics.closed_pnl_tao, 1.0)
        self.assertAlmostEqual(metrics.open_pnl_tao, 3.0)

    def test_scale_trades_preserves_realized_return(self) -> None:
        scaled = scale_trades([
            Trade("N2", 1, date(2025, 1, 1), 0.5, 0.25, "Closed"),
        ], {"N2": 1.0})
        self.assertEqual(scaled[0].size_tao, 1.0)
        self.assertAlmostEqual(scaled[0].pnl_tao, 0.5)
        self.assertAlmostEqual(scaled[0].return_pct or 0, 50.0)

    def test_cap_trade_returns_limits_only_upside(self) -> None:
        capped = cap_trade_returns([
            Trade("C1", 1, date(2025, 1, 1), 0.5, 100.0, "Closed"),
            Trade("C1", 2, date(2025, 1, 2), 0.5, -0.2, "Closed"),
        ], max_return_multiple=10)
        self.assertAlmostEqual(capped[0].pnl_tao, 5.0)
        self.assertAlmostEqual(capped[1].pnl_tao, -0.2)

    def test_partial_take_profit_reduces_only_large_winners(self) -> None:
        trade = Trade("C1", 96, date(2025, 1, 1), 0.5, 100.0, "Closed")
        adjusted = apply_partial_take_profit(trade, take_profit_return=25, take_fraction=0.5)
        self.assertAlmostEqual(adjusted.pnl_tao, 56.25)

        small_winner = Trade("C1", 97, date(2025, 1, 1), 0.5, 5.0, "Closed")
        unchanged = apply_partial_take_profit(small_winner, take_profit_return=25, take_fraction=0.5)
        self.assertAlmostEqual(unchanged.pnl_tao, 5.0)


if __name__ == "__main__":
    unittest.main()
