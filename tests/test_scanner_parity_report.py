from __future__ import annotations

import json
import unittest
from datetime import date

from src.backtest.scanner_parity_report import compare_signal_sets, run_chronological_report, to_dict


class ScannerParityReportTests(unittest.TestCase):
    def test_compare_signal_sets_reports_missing_and_extra(self) -> None:
        day = compare_signal_sets(
            date(2026, 1, 1),
            expected={("A", 1), ("B", 2)},
            actual={("A", 1), ("C", 3)},
        )

        self.assertFalse(day.passed)
        self.assertEqual(day.matched, 1)
        self.assertEqual(day.missing, [("B", 2)])
        self.assertEqual(day.extra, [("C", 3)])

    def test_to_dict_is_json_serializable(self) -> None:
        day = compare_signal_sets(date(2026, 1, 1), expected={("A", 1)}, actual={("A", 1)})

        class Report:
            passed = True
            days_checked = 1
            expected_signals = 1
            actual_signals = 1
            matched_signals = 1
            missing_signals = 0
            extra_signals = 0
            passed_days = 1
            failed_days = 0
            days = [day]

        json.dumps(to_dict(Report()))  # type: ignore[arg-type]

    def test_chronological_report_keeps_extra_signals_open(self) -> None:
        import src.backtest.scanner_parity_report as parity

        class FakeSession:
            def execute(self, *_args, **_kwargs):
                class Result:
                    def mappings(self):
                        return self

                    def all(self):
                        return []

                return Result()

        dates = [date(2026, 1, 1), date(2026, 1, 2)]
        original_get_session = parity.get_session
        original_dates = parity._date_rows_chronological
        original_expected = parity._expected_rows_for_day
        original_raw = parity._raw_insertable_for_day

        class Ctx:
            def __enter__(self):
                return FakeSession()

            def __exit__(self, *_args):
                return False

        parity.get_session = lambda: Ctx()
        parity._date_rows_chronological = lambda *_args, **_kwargs: dates
        parity._expected_rows_for_day = lambda _session, d: {("A", 1): d} if d == dates[1] else {}
        parity._raw_insertable_for_day = lambda _session, _d: {("A", 1)}
        try:
            report = run_chronological_report(limit=2)
        finally:
            parity.get_session = original_get_session
            parity._date_rows_chronological = original_dates
            parity._expected_rows_for_day = original_expected
            parity._raw_insertable_for_day = original_raw

        self.assertEqual(report.extra_signals, 1)
        self.assertEqual(report.missing_signals, 1)


if __name__ == "__main__":
    unittest.main()
