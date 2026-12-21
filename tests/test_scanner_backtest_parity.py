from __future__ import annotations

import unittest
from datetime import date

import pandas as pd

from src.backtest.strategy_c_backtest import build_strategy_c
from src.trading_signals import evaluate_promoted_signals

try:
    from src.backtest.strategy_c1_backtest import build_strategy_c1
except Exception:  # pragma: no cover - optional vectorbt/numba dependency guard
    build_strategy_c1 = None


def _frame(values: list[float], netuid: int = 7) -> pd.DataFrame:
    idx = pd.date_range("2026-01-01", periods=len(values), freq="D")
    return pd.DataFrame({netuid: values}, index=idx)


def _series_from_frame(frame: pd.DataFrame, netuid: int = 7) -> list[tuple[date, float]]:
    return [(ts.date(), float(value)) for ts, value in frame[netuid].items()]


class ScannerBacktestParityTests(unittest.TestCase):
    def test_live_c_signal_matches_promoted_backtest_c_trigger(self) -> None:
        prices = _frame([1.0] * 44 + [1.1])
        reserves = _frame([100.0] * 38 + [110.0] * 7)

        backtest_entries = build_strategy_c(prices, reserves)
        live_signal = evaluate_promoted_signals(
            7,
            "parity",
            _series_from_frame(prices),
            _series_from_frame(reserves),
            latest_score=None,
            previous_score=None,
        )

        self.assertTrue(bool(backtest_entries.loc[prices.index[-1], 7]))
        self.assertIsNotNone(live_signal)
        self.assertIn("C", live_signal.signals)

    @unittest.skipIf(build_strategy_c1 is None, "vectorbt dependency unavailable")
    def test_live_c1_signal_matches_promoted_backtest_c1_trigger(self) -> None:
        prices = _frame([1.0] * 49 + [1.1])
        reserves = _frame([10_000.0] * 42 + [11_000.0] * 8)

        backtest_entries = build_strategy_c1(prices, reserves)
        live_signal = evaluate_promoted_signals(
            7,
            "parity",
            _series_from_frame(prices),
            _series_from_frame(reserves),
            latest_score=None,
            previous_score=None,
        )

        self.assertTrue(bool(backtest_entries.loc[prices.index[-1], 7]))
        self.assertIsNotNone(live_signal)
        self.assertIn("C1", live_signal.signals)


if __name__ == "__main__":
    unittest.main()
