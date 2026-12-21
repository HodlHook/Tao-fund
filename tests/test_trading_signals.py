from __future__ import annotations

import unittest
from datetime import date, timedelta

from src.trading_signals import (
    PromotedSignal,
    RiskLimits,
    ScoreSnapshot,
    build_dry_run_report,
    evaluate_promoted_signals,
    to_position_signal_rows,
)


def _series(start: date, values: list[float]) -> list[tuple[date, float]]:
    return [(start + timedelta(days=i), value) for i, value in enumerate(values)]


class TradingSignalsTests(unittest.TestCase):
    def test_promoted_n2_requires_score_slope_and_early_momentum(self) -> None:
        start = date(2026, 1, 1)
        prices = _series(start, [1.0] * 34 + [1.2])
        reserves = _series(start, [1_000.0] * 35)
        latest = ScoreSnapshot(start + timedelta(days=34), 56, 65)
        previous = ScoreSnapshot(start + timedelta(days=27), 52, 65)

        signal = evaluate_promoted_signals(1, "n1", prices, reserves, latest, previous)

        self.assertIsNotNone(signal)
        self.assertIn("B", signal.signals)

    def test_promoted_n2_rejects_negative_score_slope(self) -> None:
        start = date(2026, 1, 1)
        prices = _series(start, [1.0] * 34 + [1.2])
        reserves = _series(start, [1_000.0] * 35)
        latest = ScoreSnapshot(start + timedelta(days=34), 56, 65)
        previous = ScoreSnapshot(start + timedelta(days=27), 58, 65)

        signal = evaluate_promoted_signals(1, "n1", prices, reserves, latest, previous)

        self.assertIsNone(signal)

    def test_a_signal_requires_three_day_confirmation(self) -> None:
        start = date(2026, 1, 1)
        prices = _series(start, [1.0] * 30 + [1.01, 1.02, 1.03, 1.04])
        reserves = _series(start, [1_000.0] * 34)
        latest = ScoreSnapshot(start + timedelta(days=30), 60, 65)
        previous = ScoreSnapshot(start + timedelta(days=23), 55, 65)

        signal = evaluate_promoted_signals(1, "n1", prices, reserves, latest, previous)

        self.assertIsNotNone(signal)
        self.assertIn("A", signal.signals)

    def test_position_rows_map_b_to_n2_and_use_promoted_c_size(self) -> None:
        start = date(2026, 1, 1)
        prices = _series(start, [1.0] * 34 + [1.2])
        reserves = _series(start, [1_000.0] * 35)
        latest = ScoreSnapshot(start + timedelta(days=34), 56, 65)
        previous = ScoreSnapshot(start + timedelta(days=27), 52, 65)
        signal = evaluate_promoted_signals(1, "n1", prices, reserves, latest, previous)
        self.assertIsNotNone(signal)

        rows = to_position_signal_rows([signal])

        by_strategy = {row["strategy"]: row for row in rows}
        self.assertEqual(by_strategy["N2"]["size_tao"], 0.5)

    def test_dry_run_report_marks_existing_open_trade(self) -> None:
        start = date(2026, 1, 1)
        prices = _series(start, [1.0] * 34 + [1.2])
        reserves = _series(start, [1_000.0] * 35)
        latest = ScoreSnapshot(start + timedelta(days=34), 56, 65)
        previous = ScoreSnapshot(start + timedelta(days=27), 52, 65)
        signal = evaluate_promoted_signals(1, "n1", prices, reserves, latest, previous)
        self.assertIsNotNone(signal)

        class FakeSession:
            def execute(self, _sql):
                class Result:
                    def mappings(self):
                        return self

                    def all(self):
                        return [{"id": 7, "strategy": "N2", "netuid": 1, "entry_date": date(2026, 1, 2), "size_tao": 0.5, "pnl": 0.1}]

                return Result()

        import src.trading_signals as trading_signals
        original = trading_signals.load_promoted_scanner_signals
        trading_signals.load_promoted_scanner_signals = lambda _session: [signal]
        try:
            report = build_dry_run_report(FakeSession())
        finally:
            trading_signals.load_promoted_scanner_signals = original

        self.assertEqual(report.total_signal_rows, 1)
        self.assertEqual(report.already_open_rows, 1)
        self.assertEqual(report.would_insert_rows, 0)
        self.assertTrue(report.candidates[0].already_open)
        self.assertEqual(report.candidates[0].open_trade_id, 7)

    def test_dry_run_applies_capital_risk_limits(self) -> None:
        signals = [
            PromotedSignal(
                netuid=i,
                name=f"n{i}",
                price=1.0,
                pool_tao=1_000.0,
                pchg7=10.0,
                pchg30=10.0,
                rchg7=10.0,
                range30=1.0,
                price_pct_of_ath=1.0,
                parabolic_score=60.0,
                flow_score=70.0,
                score_slope=1.0,
                signals=["B"],
                insert_signals=["B"],
            )
            for i in range(1, 6)
        ]

        class FakeSession:
            def execute(self, _sql):
                class Result:
                    def mappings(self):
                        return self

                    def all(self):
                        return []

                return Result()

        import src.trading_signals as trading_signals
        original = trading_signals.load_promoted_scanner_signals
        trading_signals.load_promoted_scanner_signals = lambda _session: signals
        try:
            report = build_dry_run_report(FakeSession(), RiskLimits(max_new_tao=1.0, max_total_open_tao=25.0, max_new_positions=10))
        finally:
            trading_signals.load_promoted_scanner_signals = original

        self.assertEqual(report.total_signal_rows, 5)
        self.assertEqual(report.would_insert_rows, 2)
        self.assertEqual(report.blocked_by_risk_rows, 3)
        self.assertAlmostEqual(report.required_tao, 1.0)
        self.assertEqual(report.candidates[2].risk_status, "blocked")


if __name__ == "__main__":
    unittest.main()
