from __future__ import annotations

import unittest

from src.fund.product import return_attribution, strategy_profile


class FundProductTests(unittest.TestCase):
    def test_strategy_codes_have_human_display_names(self) -> None:
        expected = {
            "A": "Core Momentum",
            "N2": "Liquidity Breakout",
            "B": "Liquidity Breakout",
            "C": "Floor Revival",
            "C1": "Continuation Pullback",
        }
        for code, display_name in expected.items():
            with self.subTest(code=code):
                profile = strategy_profile(code)
                self.assertEqual(profile["display_name"], display_name)
                self.assertNotEqual(profile["display_name"], code)
                self.assertTrue(profile["thesis"])
                self.assertTrue(profile["invalidation"])

    def test_return_attribution_separates_partial_tp_and_carry(self) -> None:
        attribution = return_attribution(
            size_tao=1.0,
            entry_price=2.0,
            current_price=8.0,
            realized_tao=3.0,
            remaining_alpha_qty=0.25,
            staking_carry_tao=0.1,
        )

        self.assertAlmostEqual(attribution["current_value_tao"], 5.0)
        self.assertAlmostEqual(attribution["realized_pnl_tao"], 2.5)
        self.assertAlmostEqual(attribution["unrealized_pnl_tao"], 1.5)
        self.assertAlmostEqual(attribution["price_pnl_tao"], 4.0)
        self.assertAlmostEqual(attribution["staking_carry_tao"], 0.1)
        self.assertAlmostEqual(attribution["total_pnl_tao"], 4.1)


if __name__ == "__main__":
    unittest.main()
