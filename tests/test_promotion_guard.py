from __future__ import annotations

import json
import unittest
from datetime import date, timedelta

from src.backtest.promotion_guard import evaluate_promotion, to_dict
from src.backtest.robustness import Trade


def _winning_trades(count: int = 30) -> list[Trade]:
    start = date(2025, 1, 1)
    return [
        Trade("A", i, start + timedelta(days=i), 1.0, 0.1, "Closed")
        for i in range(count)
    ]


class PromotionGuardTests(unittest.TestCase):
    def test_promotion_passes_when_candidate_keeps_pnl_and_core_gates(self) -> None:
        evaluation = evaluate_promotion(
            _winning_trades(),
            baseline="current",
            candidate="current",
            min_pnl_retention=0.75,
        )
        self.assertTrue(evaluation.passed)
        self.assertEqual(evaluation.failures, ())

    def test_promotion_fails_when_retention_is_too_low(self) -> None:
        evaluation = evaluate_promotion(
            _winning_trades(),
            baseline="current",
            candidate="current",
            min_pnl_retention=1.1,
        )
        self.assertFalse(evaluation.passed)
        self.assertIn("pnl_retention<1.10", evaluation.failures)

    def test_report_dict_is_json_serializable(self) -> None:
        evaluation = evaluate_promotion(_winning_trades(), baseline="current", candidate="current")
        json.dumps(to_dict(evaluation))


if __name__ == "__main__":
    unittest.main()
