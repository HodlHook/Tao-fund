from __future__ import annotations

import unittest

import pandas as pd

from src.backtest.strategy_c_backtest import build_strategy_c, simulate_strategy_c_simple


class StrategyCTests(unittest.TestCase):
    def test_strategy_c_trigger_requires_price_pool_compression_and_small_pool(self) -> None:
        idx = pd.date_range("2025-01-01", periods=40, freq="D")
        prices = pd.DataFrame({1: [1.0] * 33 + [1.1] * 7}, index=idx)
        reserves = pd.DataFrame({1: [100.0] * 33 + [106.0] * 7}, index=idx)

        entries = build_strategy_c(
            prices,
            reserves,
            pchg7_min=8.0,
            rchg7_min=5.0,
            range30_max=40.0,
            pool_max_tao=3000.0,
        )

        self.assertTrue(bool(entries.loc[idx[33], 1]))

        entries_large_pool = build_strategy_c(
            prices,
            reserves * 40,
            pchg7_min=8.0,
            rchg7_min=5.0,
            range30_max=40.0,
            pool_max_tao=3000.0,
        )
        self.assertFalse(bool(entries_large_pool.any().any()))

    def test_simple_simulator_trails_peak_and_ignores_duplicate_entries(self) -> None:
        idx = pd.date_range("2025-01-01", periods=5, freq="D")
        prices = pd.DataFrame({7: [1.0, 1.2, 1.4, 1.0, 2.0]}, index=idx)
        entries = pd.DataFrame({7: [True, True, False, False, True]}, index=idx)

        trades = simulate_strategy_c_simple(prices, entries, size=0.25, trail_stop=0.25, fee=0.0)

        self.assertEqual(len(trades), 2)
        self.assertEqual(str(trades.iloc[0]["Entry Timestamp"])[:10], "2025-01-01")
        self.assertEqual(str(trades.iloc[0]["Exit Timestamp"])[:10], "2025-01-04")
        self.assertAlmostEqual(float(trades.iloc[0]["Return"]), 0.0)
        self.assertEqual(str(trades.iloc[1]["Entry Timestamp"])[:10], "2025-01-05")
        self.assertEqual(trades.iloc[1]["Status"], "Open")


if __name__ == "__main__":
    unittest.main()
