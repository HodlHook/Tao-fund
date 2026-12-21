"""Historical scanner-vs-backtest parity report.

Replays the shared live scanner rules for historical dates and compares the
signals against promoted rows in `backtest_trades`. This is the guard that tells
us if live scanner logic drifted from promoted backtest entry logic.
"""

from __future__ import annotations

import argparse
import json
from dataclasses import dataclass
from datetime import date

from sqlalchemy import text

from src.db.connection import get_session
from src.trading_signals import load_promoted_scanner_signals_as_of

STRATEGY_TO_LABEL = {"A": "A", "N2": "B", "C": "C", "C1": "C1"}


@dataclass(frozen=True)
class ParityDay:
    entry_date: date
    expected: int
    actual: int
    matched: int
    missing: list[tuple[str, int]]
    extra: list[tuple[str, int]]

    @property
    def passed(self) -> bool:
        return not self.missing and not self.extra


@dataclass(frozen=True)
class ParityReport:
    days_checked: int
    expected_signals: int
    actual_signals: int
    matched_signals: int
    missing_signals: int
    extra_signals: int
    passed_days: int
    failed_days: int
    days: list[ParityDay]

    @property
    def passed(self) -> bool:
        return self.failed_days == 0


def compare_signal_sets(
    entry_date: date,
    expected: set[tuple[str, int]],
    actual: set[tuple[str, int]],
) -> ParityDay:
    missing = sorted(expected - actual)
    extra = sorted(actual - expected)
    return ParityDay(
        entry_date=entry_date,
        expected=len(expected),
        actual=len(actual),
        matched=len(expected & actual),
        missing=missing,
        extra=extra,
    )


def _date_rows(session, limit: int, from_date: date | None, to_date: date | None) -> list[date]:
    filters = ["strategy IN ('A', 'N2', 'C', 'C1')"]
    params: dict[str, object] = {"limit": limit}
    if from_date is not None:
        filters.append("entry_date >= :from_date")
        params["from_date"] = from_date
    if to_date is not None:
        filters.append("entry_date <= :to_date")
        params["to_date"] = to_date

    rows = session.execute(
        text(f"""
            SELECT DISTINCT entry_date
            FROM backtest_trades
            WHERE {" AND ".join(filters)}
            ORDER BY entry_date DESC
            LIMIT :limit
        """),
        params,
    ).mappings().all()
    return [row["entry_date"] for row in rows]


def _date_rows_chronological(session, limit: int, from_date: date | None, to_date: date | None) -> list[date]:
    return sorted(_date_rows(session, limit=limit, from_date=from_date, to_date=to_date))


def _expected_for_day(session, entry_date: date) -> set[tuple[str, int]]:
    rows = session.execute(
        text("""
            SELECT strategy, netuid
            FROM backtest_trades
            WHERE entry_date = :entry_date
              AND strategy IN ('A', 'N2', 'C', 'C1')
        """),
        {"entry_date": entry_date},
    ).mappings().all()
    return {
        (STRATEGY_TO_LABEL[str(row["strategy"])], int(row["netuid"]))
        for row in rows
    }


def _expected_rows_for_day(session, entry_date: date) -> dict[tuple[str, int], date | None]:
    rows = session.execute(
        text("""
            SELECT strategy, netuid, exit_date
            FROM backtest_trades
            WHERE entry_date = :entry_date
              AND strategy IN ('A', 'N2', 'C', 'C1')
        """),
        {"entry_date": entry_date},
    ).mappings().all()
    return {
        (STRATEGY_TO_LABEL[str(row["strategy"])], int(row["netuid"])): row["exit_date"]
        for row in rows
    }


def _raw_insertable_for_day(session, entry_date: date) -> set[tuple[str, int]]:
    signals = load_promoted_scanner_signals_as_of(session, entry_date)
    return {
        (label, signal.netuid)
        for signal in signals
        for label in signal.insert_signals
    }


def _actual_for_day(session, entry_date: date) -> set[tuple[str, int]]:
    active_rows = session.execute(
        text("""
            SELECT strategy, netuid
            FROM backtest_trades
            WHERE entry_date < :entry_date
              AND strategy IN ('A', 'N2', 'C', 'C1')
              AND (exit_date IS NULL OR exit_date >= :entry_date)
        """),
        {"entry_date": entry_date},
    ).mappings().all()
    active_keys = {
        (STRATEGY_TO_LABEL[str(row["strategy"])], int(row["netuid"]))
        for row in active_rows
    }
    raw = _raw_insertable_for_day(session, entry_date)
    return raw - active_keys


def run_report(
    *,
    limit: int = 30,
    from_date: date | None = None,
    to_date: date | None = None,
) -> ParityReport:
    with get_session() as session:
        dates = _date_rows(session, limit=limit, from_date=from_date, to_date=to_date)
        days = [
            compare_signal_sets(
                entry_date=entry_date,
                expected=_expected_for_day(session, entry_date),
                actual=_actual_for_day(session, entry_date),
            )
            for entry_date in dates
        ]

    return ParityReport(
        days_checked=len(days),
        expected_signals=sum(day.expected for day in days),
        actual_signals=sum(day.actual for day in days),
        matched_signals=sum(day.matched for day in days),
        missing_signals=sum(len(day.missing) for day in days),
        extra_signals=sum(len(day.extra) for day in days),
        passed_days=sum(1 for day in days if day.passed),
        failed_days=sum(1 for day in days if not day.passed),
        days=days,
    )


def run_chronological_report(
    *,
    limit: int = 30,
    from_date: date | None = None,
    to_date: date | None = None,
) -> ParityReport:
    """
    Replay scanner insert signals through time with its own open-position state.

    Matched scanner entries inherit the corresponding backtest exit date so the
    replay can reopen later historical trades. Extra scanner entries remain open
    through the checked window, intentionally exposing cascading divergence.
    """
    with get_session() as session:
        dates = _date_rows_chronological(session, limit=limit, from_date=from_date, to_date=to_date)
        open_actual: dict[tuple[str, int], date | None] = {}
        days: list[ParityDay] = []
        if dates:
            seed_rows = session.execute(
                text("""
                    SELECT strategy, netuid, exit_date
                    FROM backtest_trades
                    WHERE entry_date < :first_date
                      AND strategy IN ('A', 'N2', 'C', 'C1')
                      AND (exit_date IS NULL OR exit_date >= :first_date)
                """),
                {"first_date": dates[0]},
            ).mappings().all()
            open_actual = {
                (STRATEGY_TO_LABEL[str(row["strategy"])], int(row["netuid"])): row["exit_date"]
                for row in seed_rows
            }

        for entry_date in dates:
            open_actual = {
                key: exit_date
                for key, exit_date in open_actual.items()
                if exit_date is None or exit_date >= entry_date
            }
            expected_rows = _expected_rows_for_day(session, entry_date)
            expected = set(expected_rows)
            actual = _raw_insertable_for_day(session, entry_date) - set(open_actual)
            days.append(compare_signal_sets(entry_date, expected, actual))

            for key in actual:
                open_actual[key] = expected_rows.get(key)

    return ParityReport(
        days_checked=len(days),
        expected_signals=sum(day.expected for day in days),
        actual_signals=sum(day.actual for day in days),
        matched_signals=sum(day.matched for day in days),
        missing_signals=sum(len(day.missing) for day in days),
        extra_signals=sum(len(day.extra) for day in days),
        passed_days=sum(1 for day in days if day.passed),
        failed_days=sum(1 for day in days if not day.passed),
        days=days,
    )


def to_dict(report: ParityReport) -> dict:
    return {
        "passed": report.passed,
        "days_checked": report.days_checked,
        "expected_signals": report.expected_signals,
        "actual_signals": report.actual_signals,
        "matched_signals": report.matched_signals,
        "missing_signals": report.missing_signals,
        "extra_signals": report.extra_signals,
        "passed_days": report.passed_days,
        "failed_days": report.failed_days,
        "days": [
            {
                "entry_date": str(day.entry_date),
                "passed": day.passed,
                "expected": day.expected,
                "actual": day.actual,
                "matched": day.matched,
                "missing": [{"signal": label, "netuid": netuid} for label, netuid in day.missing],
                "extra": [{"signal": label, "netuid": netuid} for label, netuid in day.extra],
            }
            for day in report.days
        ],
    }


def _parse_date(value: str | None) -> date | None:
    return date.fromisoformat(value) if value else None


def main() -> None:
    parser = argparse.ArgumentParser(description="Replay scanner/backtest parity over historical entry dates.")
    parser.add_argument("--limit", type=int, default=30, help="Number of latest entry dates to check.")
    parser.add_argument("--from-date", help="Earliest entry date to check, YYYY-MM-DD.")
    parser.add_argument("--to-date", help="Latest entry date to check, YYYY-MM-DD.")
    parser.add_argument("--chronological", action="store_true", help="Replay dates in order with scanner open-position state.")
    parser.add_argument("--json", action="store_true", help="Print machine-readable JSON.")
    args = parser.parse_args()

    run = run_chronological_report if args.chronological else run_report
    report = run(limit=args.limit, from_date=_parse_date(args.from_date), to_date=_parse_date(args.to_date))

    if args.json:
        print(json.dumps(to_dict(report), indent=2, sort_keys=True))
        return

    print("SCANNER / BACKTEST PARITY" + (" (CHRONOLOGICAL)" if args.chronological else ""))
    print(f"passed:          {report.passed}")
    print(f"days checked:    {report.days_checked}")
    print(f"matched signals: {report.matched_signals}/{report.expected_signals}")
    print(f"missing signals: {report.missing_signals}")
    print(f"extra signals:   {report.extra_signals}")
    print(f"failed days:     {report.failed_days}")
    for day in report.days:
        if day.passed:
            continue
        print()
        print(f"{day.entry_date}: expected={day.expected} actual={day.actual} matched={day.matched}")
        if day.missing:
            print("  missing:", ", ".join(f"{label}:{netuid}" for label, netuid in day.missing[:20]))
        if day.extra:
            print("  extra:  ", ", ".join(f"{label}:{netuid}" for label, netuid in day.extra[:20]))


if __name__ == "__main__":
    main()
