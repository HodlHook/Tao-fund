from __future__ import annotations

import unittest

from src.pipeline.position_tracker import _PriceRow, _replay_trade


class PositionTrackerTests(unittest.TestCase):
    def test_c1_partial_take_profit_then_closes_remaining_position(self) -> None:
        result = _replay_trade(
            prices=[
                _PriceRow("2026-01-01", 1.0),
                _PriceRow("2026-01-02", 26.0),
                _PriceRow("2026-01-03", 19.0),
            ],
            entry_date="2026-01-01",
            entry_price=1.0,
            strategy="C1",
            scores=[],
            size_tao=0.5,
        )

        self.assertTrue(result.partial_take_profit)
        self.assertEqual(result.partial_take_profit_date, "2026-01-02")
        self.assertAlmostEqual(result.realized_tao, 6.5)
        self.assertAlmostEqual(result.remaining_alpha_qty, 0.25)
        self.assertEqual(result.exit_date, "2026-01-03")
        self.assertAlmostEqual(result.pnl or 0.0, 10.75)

    def test_insert_requires_operator_approval(self) -> None:
        from src.pipeline.position_tracker import insert_new_signals

        with self.assertRaises(ValueError):
            insert_new_signals(operator=None)


if __name__ == "__main__":
    unittest.main()
