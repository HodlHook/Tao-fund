from __future__ import annotations

import unittest
from datetime import date

from src.backtest.c1_derisk_lab import DeriskSpec, transform_c1
from src.backtest.robustness import Trade
from src.backtest.strategy_filter_lab import FeaturedTrade, FilterSpec, apply_filter


class StrategyLabTests(unittest.TestCase):
    def test_feature_filter_rejects_overextended_n2(self) -> None:
        rows = [
            FeaturedTrade(
                trade=Trade("N2", 1, date(2025, 1, 1), 0.5, 0.2, "Closed"),
                price_chg_7d=30,
                price_chg_14d=40,
                price_chg_30d=80,
                reserve_chg_7d=10,
                reserve_chg_14d=12,
                range_30d=35,
                pool_tao=1000,
                parabolic_score=54,
                flow_score=66,
                score_slope=4,
            ),
            FeaturedTrade(
                trade=Trade("N2", 2, date(2025, 1, 1), 0.5, 0.1, "Closed"),
                price_chg_7d=120,
                price_chg_14d=140,
                price_chg_30d=300,
                reserve_chg_7d=10,
                reserve_chg_14d=12,
                range_30d=200,
                pool_tao=1000,
                parabolic_score=54,
                flow_score=66,
                score_slope=4,
            ),
        ]
        filtered = apply_filter(rows, FilterSpec("early", pchg7_min=0, pchg7_max=75, pchg30_max=100))
        self.assertEqual([t.netuid for t in filtered], [1])

    def test_c1_cap_and_take_profit_transform(self) -> None:
        trades = [Trade("C1", 96, date(2025, 1, 1), 0.5, 100.0, "Open")]
        capped = transform_c1(trades, DeriskSpec("cap", size_tao=0.25, cap_return=25))
        self.assertEqual(capped[0].size_tao, 0.25)
        self.assertAlmostEqual(capped[0].pnl_tao, 6.25)

        partial = transform_c1(
            trades,
            DeriskSpec("partial", size_tao=0.5, take_profit_return=10, take_fraction=0.5),
        )
        # Original profit multiple is 200x. Half at 10x and half at 200x = 105x.
        self.assertAlmostEqual(partial[0].pnl_tao, 52.5)


if __name__ == "__main__":
    unittest.main()
