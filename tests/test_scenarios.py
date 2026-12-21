from __future__ import annotations

import unittest
from datetime import date

from src.backtest.robustness import Trade
from src.backtest.scenarios import SCENARIOS, apply_scenario


class ScenarioTests(unittest.TestCase):
    def test_core_only_excludes_n2_and_c1(self) -> None:
        trades = [
            Trade("A", 1, date(2025, 1, 1), 1.0, 0.5, "Closed"),
            Trade("C", 2, date(2025, 1, 2), 0.25, 0.25, "Closed"),
            Trade("N2", 3, date(2025, 1, 3), 0.5, 0.5, "Closed"),
            Trade("C1", 4, date(2025, 1, 4), 0.5, 10.0, "Open"),
        ]
        scaled = apply_scenario(trades, "core-only")
        self.assertEqual([t.strategy for t in scaled], ["A", "C"])
        self.assertEqual([t.size_tao for t in scaled], [1.0, 0.5])
        self.assertAlmostEqual(scaled[1].pnl_tao, 0.5)

    def test_risk_capped_reduces_n2_and_c1_but_raises_c(self) -> None:
        trades = [
            Trade("N2", 1, date(2025, 1, 1), 0.5, 0.5, "Closed"),
            Trade("C", 2, date(2025, 1, 2), 0.25, 0.25, "Closed"),
            Trade("C1", 3, date(2025, 1, 3), 0.5, 1.0, "Closed"),
        ]
        scaled = apply_scenario(trades, "risk-capped")
        by_strategy = {t.strategy: t for t in scaled}
        self.assertEqual(by_strategy["N2"].size_tao, 0.25)
        self.assertAlmostEqual(by_strategy["N2"].pnl_tao, 0.25)
        self.assertEqual(by_strategy["C"].size_tao, 0.5)
        self.assertAlmostEqual(by_strategy["C"].pnl_tao, 0.5)
        self.assertEqual(by_strategy["C1"].size_tao, 0.25)
        self.assertAlmostEqual(by_strategy["C1"].pnl_tao, 0.5)

    def test_cap_return_applies_after_scaling(self) -> None:
        trades = [Trade("C1", 96, date(2025, 1, 1), 0.5, 601.0, "Open")]
        scaled = apply_scenario(trades, "risk-capped", cap_return=50)
        self.assertEqual(scaled[0].size_tao, 0.25)
        self.assertAlmostEqual(scaled[0].pnl_tao, 12.5)

    def test_closed_only_removes_open_positions(self) -> None:
        trades = [
            Trade("A", 1, date(2025, 1, 1), 1.0, 0.5, "Closed"),
            Trade("A", 2, date(2025, 1, 2), 1.0, 3.0, "Open"),
        ]
        scaled = apply_scenario(trades, "current", closed_only=True)
        self.assertEqual(len(scaled), 1)
        self.assertEqual(scaled[0].status, "Closed")

    def test_current_uses_promoted_c_size(self) -> None:
        trades = [Trade("C", 96, date(2025, 1, 1), 0.25, 1.0, "Closed")]
        scaled = apply_scenario(trades, "current")
        self.assertEqual(scaled[0].size_tao, 0.5)
        self.assertAlmostEqual(scaled[0].pnl_tao, 2.0)

    def test_robust_v1_is_promoted_alias_without_extra_c1_transform(self) -> None:
        trades = [Trade("C1", 96, date(2025, 1, 1), 0.5, 100.0, "Closed")]
        scaled = apply_scenario(trades, "robust-v1")
        self.assertEqual(scaled[0].size_tao, 0.5)
        self.assertAlmostEqual(scaled[0].pnl_tao, 100.0)

    def test_current_generation_has_no_overlay_filter(self) -> None:
        self.assertIsNone(SCENARIOS["current"].n2_filter)
        self.assertIsNone(SCENARIOS["robust-v1"].n2_filter)


if __name__ == "__main__":
    unittest.main()
