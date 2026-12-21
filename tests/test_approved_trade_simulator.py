from __future__ import annotations

import unittest

import pandas as pd

from src.backtest.approved_trade_simulator import _apply_exit_logic, _open_trade


class ApprovedTradeSimulatorTests(unittest.TestCase):
    def test_c1_takes_half_profit_at_25x_and_keeps_remainder_open(self) -> None:
        trade = _open_trade("C1", 96, pd.Timestamp("2025-01-01"), 1.0)

        closed = _apply_exit_logic(
            trade,
            pd.Timestamp("2025-01-02"),
            price=26.0,
            reserve=None,
            score_lookup={},
        )

        self.assertFalse(closed)
        self.assertTrue(trade.partial_take_profit_done)
        self.assertAlmostEqual(trade.realized_tao, 6.5)
        self.assertAlmostEqual(trade.alpha_qty, 0.25)

    def test_c1_partial_take_profit_matches_guard_formula_at_final_exit(self) -> None:
        trade = _open_trade("C1", 96, pd.Timestamp("2025-01-01"), 1.0)
        _apply_exit_logic(trade, pd.Timestamp("2025-01-02"), price=201.0, reserve=None, score_lookup={})
        trade.exit_date = pd.Timestamp("2025-01-03")
        trade.exit_price = 201.0
        trade.exit_reason = "STILL_OPEN"

        # Half at +25x and half at +200x = +112.5x on a 0.5 TAO position.
        self.assertAlmostEqual(trade.pnl_tao, 56.25)


if __name__ == "__main__":
    unittest.main()
