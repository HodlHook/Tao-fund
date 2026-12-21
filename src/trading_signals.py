"""Promoted live scanner rules shared by API and dry-run position tracking."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from typing import Iterable

from sqlalchemy import text

from src.config import settings

POSITION_SIZE_TAO = {"A": 1.0, "N2": 0.5, "C": 0.5, "C1": 0.5}
SCANNER_LABEL = {"A": "A", "N2": "B", "C": "C", "C1": "C1"}
DB_STRATEGY = {"A": "A", "B": "N2", "C": "C", "C1": "C1"}


@dataclass(frozen=True)
class RiskLimits:
    max_new_tao: float
    max_total_open_tao: float
    max_new_positions: int


def default_risk_limits() -> RiskLimits:
    return RiskLimits(
        max_new_tao=settings.trading_max_new_tao,
        max_total_open_tao=settings.trading_max_total_open_tao,
        max_new_positions=settings.trading_max_new_positions,
    )


@dataclass(frozen=True)
class ScoreSnapshot:
    score_day: date
    parabolic_score: float
    flow_score: float


@dataclass(frozen=True)
class PromotedSignal:
    netuid: int
    name: str | None
    price: float
    pool_tao: float
    pchg7: float | None
    pchg30: float | None
    rchg7: float | None
    range30: float | None
    price_pct_of_ath: float | None
    parabolic_score: float | None
    flow_score: float | None
    score_slope: float | None
    signals: list[str]
    insert_signals: list[str]
    days_active: int | None = None


@dataclass(frozen=True)
class DryRunCandidate:
    netuid: int
    name: str | None
    strategy: str
    scanner_label: str
    entry_price: float
    size_tao: float
    already_open: bool
    would_insert: bool
    risk_status: str
    risk_reason: str | None
    approval_required: bool
    open_trade_id: int | None
    open_entry_date: str | None
    open_pnl_tao: float | None
    pchg7: float | None
    rchg7: float | None
    range30: float | None
    price_pct_of_ath: float | None
    parabolic_score: float | None
    flow_score: float | None
    score_slope: float | None
    days_active: int | None


@dataclass(frozen=True)
class DryRunReport:
    total_signal_rows: int
    already_open_rows: int
    would_insert_rows: int
    blocked_by_risk_rows: int
    required_tao: float
    open_tao: float
    risk_passed: bool
    risk_messages: list[str]
    limits: RiskLimits
    by_strategy: dict[str, dict[str, float | int]]
    candidates: list[DryRunCandidate]


def _pct(now: float | None, old: float | None) -> float | None:
    if now is None or old is None or old <= 0:
        return None
    return (now - old) / old * 100


def _value_at_or_before(series: list[tuple[date, float]], target: date) -> float | None:
    value: float | None = None
    for d, v in series:
        if d <= target:
            value = v
        else:
            break
    return value


def _observed_value_before(
    series: list[tuple[date, float]],
    current_day: date,
    observations: int,
) -> tuple[date, float] | None:
    prior_or_current = [(d, v) for d, v in series if d <= current_day]
    if len(prior_or_current) <= observations:
        return None
    return prior_or_current[-(observations + 1)]


def _range_before(series: list[tuple[date, float]], current_day: date, days: int = 30) -> float | None:
    prior_values = [v for d, v in series if d < current_day]
    # Match promoted C/C1 backtests: p.iloc[max(0, i - 31): i - 1].
    end = max(0, len(prior_values) - 1)
    start = max(0, end - days)
    values = prior_values[start:end]
    if len(values) < 14 or min(values) <= 0:
        return None
    return (max(values) - min(values)) / min(values) * 100


def _ema_floor(series: list[tuple[date, float]], current_day: date) -> float | None:
    floor_w, ema_span = 30, 7
    values = [v for d, v in series if d < current_day]
    sub = values[-(floor_w + ema_span + 5):]
    if len(sub) < floor_w:
        return None

    # Match strategy_c1_backtest._ema_floor: rolling 30d min with min_periods=15,
    # then EMA all available rolling-min values.
    raw_mins = [
        min(sub[max(0, i - floor_w + 1): i + 1])
        for i in range(len(sub))
        if len(sub[max(0, i - floor_w + 1): i + 1]) >= floor_w // 2
    ]
    if len(raw_mins) < 2:
        return None

    alpha = 2.0 / (ema_span + 1)
    ema = raw_mins[0]
    for value in raw_mins[1:]:
        ema = value * alpha + ema * (1 - alpha)
    return ema


def _series_streak(
    strategy: str,
    prices: list[tuple[date, float]],
    reserves: list[tuple[date, float]],
    current_day: date,
) -> int:
    streak = 0
    for offset in range(1, min(30, len(prices) - 8)):
        day = current_day - timedelta(days=offset)
        p0 = _value_at_or_before(prices, day)
        r0 = _value_at_or_before(reserves, day)
        p7 = _value_at_or_before(prices, day - timedelta(days=7))
        r7 = _value_at_or_before(reserves, day - timedelta(days=7))
        pchg7 = _pct(p0, p7)
        rchg7 = _pct(r0, r7)
        range30 = _range_before(prices, day)

        c_met = (
            pchg7 is not None and pchg7 >= 8
            and rchg7 is not None and rchg7 >= 5
            and range30 is not None and range30 < 40
            and r0 is not None and r0 < 3_000
        )
        c1_met = (
            pchg7 is not None and pchg7 >= 5
            and rchg7 is not None and rchg7 >= 5
            and range30 is not None and range30 < 50
            and r0 is not None and r0 < 50_000
        )
        if (strategy == "C" and c_met) or (strategy == "C1" and c1_met):
            streak += 1
        else:
            break
    return streak


def evaluate_promoted_signals(
    netuid: int,
    name: str | None,
    prices: list[tuple[date, float]],
    reserves: list[tuple[date, float]],
    latest_score: ScoreSnapshot | None,
    previous_score: ScoreSnapshot | None,
) -> PromotedSignal | None:
    if len(prices) < 10 or not reserves:
        return None

    prices = sorted(prices, key=lambda row: row[0])
    reserves = sorted(reserves, key=lambda row: row[0])
    current_day, p0 = prices[-1]
    observed_price_count = len([1 for d, _ in prices if d <= current_day])
    r_latest = _value_at_or_before(reserves, current_day)
    if p0 <= 0 or r_latest is None or r_latest <= 0:
        return None

    p7 = _value_at_or_before(prices, current_day - timedelta(days=7))
    p30 = _value_at_or_before(prices, current_day - timedelta(days=30))
    r7 = _value_at_or_before(reserves, current_day - timedelta(days=7))
    pchg7 = _pct(p0, p7)
    pchg30 = _pct(p0, p30)
    rchg7 = _pct(r_latest, r7)
    range30 = _range_before(prices, current_day)

    # C/C1 backtests use p.iloc[i-7] and reserves reindexed to price observations.
    # Keep A/N2 on calendar/checkpoint lookbacks, but use observation lookbacks here.
    p7_observed = _observed_value_before(prices, current_day, 7)
    pchg7_observed = _pct(p0, p7_observed[1] if p7_observed else None)
    r7_observed = (
        _value_at_or_before(reserves, p7_observed[0])
        if p7_observed is not None
        else None
    )
    rchg7_observed = _pct(r_latest, r7_observed)

    floor = _ema_floor(prices, current_day)
    price_pct_of_floor = _pct(p0, floor)

    parabolic = latest_score.parabolic_score if latest_score else None
    flow = latest_score.flow_score if latest_score else None
    score_slope = (
        latest_score.parabolic_score - previous_score.parabolic_score
        if latest_score is not None and previous_score is not None
        else None
    )

    signals: list[str] = []
    insert_signals: list[str] = []

    price_at_score = _value_at_or_before(prices, latest_score.score_day) if latest_score else None
    reserve_at_score = _value_at_or_before(reserves, latest_score.score_day) if latest_score else None
    price_30_before_score = (
        _value_at_or_before(prices, latest_score.score_day - timedelta(days=30))
        if latest_score
        else None
    )
    pchg30_at_score = _pct(price_at_score, price_30_before_score)

    # A is a checkpoint signal with delayed confirmation. Its base conditions
    # must be evaluated at the score checkpoint, not on the later confirmation day.
    a_base = (
        parabolic is not None and parabolic >= 55
        and flow is not None and flow >= 60
        and reserve_at_score is not None and reserve_at_score < 50_000
        and pchg30_at_score is not None and pchg30_at_score <= 5
    )
    if a_base and latest_score is not None:
        score_day = latest_score.score_day
        delayed_confirmed = (
            current_day >= score_day + timedelta(days=3)
            and price_at_score is not None and p0 >= price_at_score
            and reserve_at_score is not None and r_latest >= reserve_at_score
        )
        if delayed_confirmed:
            signals.append("A")
            if current_day == score_day + timedelta(days=3):
                insert_signals.append("A")

    n2_promoted = (
        not a_base
        and parabolic is not None and parabolic >= 55
        and flow is not None and flow >= 60
        and r_latest < 50_000
        and score_slope is not None and score_slope > 0
        and pchg7 is not None and 5 <= pchg7 <= 50
        and pchg30 is not None and pchg30 <= 50
    )
    if n2_promoted:
        signals.append("B")
        if latest_score is not None and current_day == latest_score.score_day:
            insert_signals.append("B")

    c_signal = (
        observed_price_count >= 33
        and pchg7_observed is not None and pchg7_observed >= 8
        and rchg7_observed is not None and rchg7_observed >= 5
        and range30 is not None and range30 < 40
        and r_latest < 3_000
    )
    if c_signal:
        signals.append("C")
        insert_signals.append("C")

    c1_signal = (
        observed_price_count >= 41
        and price_pct_of_floor is not None and 0 <= price_pct_of_floor <= 30
        and pchg7_observed is not None and pchg7_observed >= 5
        and rchg7_observed is not None and rchg7_observed >= 5
        and range30 is not None and range30 < 50
        and r_latest < 50_000
    )
    if c1_signal:
        signals.append("C1")
        insert_signals.append("C1")

    if not signals:
        return None

    days_active = None
    if c_signal:
        days_active = _series_streak("C", prices, reserves, current_day)
    elif c1_signal:
        days_active = _series_streak("C1", prices, reserves, current_day)

    return PromotedSignal(
        netuid=netuid,
        name=name,
        price=p0,
        pool_tao=r_latest,
        pchg7=pchg7_observed if c_signal or c1_signal else pchg7,
        pchg30=pchg30,
        rchg7=rchg7_observed if c_signal or c1_signal else rchg7,
        range30=range30,
        price_pct_of_ath=price_pct_of_floor,
        parabolic_score=parabolic,
        flow_score=flow,
        score_slope=score_slope,
        signals=signals,
        insert_signals=insert_signals,
        days_active=days_active,
    )


def load_promoted_scanner_signals_as_of(session, as_of: date | None = None) -> list[PromotedSignal]:
    as_of = as_of or date.today()
    price_rows = session.execute(text("""
        SELECT DISTINCT ON (netuid, block_day)
            netuid,
            ('2025-02-14'::date + ((block_number - 4920000) / 7200)::int) AS block_day,
            alpha_price_tao
        FROM subnet_pool_snapshots
        WHERE netuid != 0
          AND alpha_price_tao IS NOT NULL AND alpha_price_tao > 0
          AND ('2025-02-14'::date + ((block_number - 4920000) / 7200)::int) <= CAST(:as_of AS date)
          AND ('2025-02-14'::date + ((block_number - 4920000) / 7200)::int) >= CAST(:as_of AS date) - INTERVAL '120 days'
        ORDER BY netuid, block_day, block_number DESC
    """), {"as_of": as_of}).mappings().all()

    reserve_rows = session.execute(text("""
        SELECT DISTINCT ON (netuid, block_day)
            netuid,
            ('2025-02-14'::date + ((block_number - 4920000) / 7200)::int) AS block_day,
            tao_reserve
        FROM subnet_pool_snapshots
        WHERE netuid != 0
          AND tao_reserve > 1
          AND ('2025-02-14'::date + ((block_number - 4920000) / 7200)::int) <= CAST(:as_of AS date)
          AND ('2025-02-14'::date + ((block_number - 4920000) / 7200)::int) >= CAST(:as_of AS date) - INTERVAL '120 days'
        ORDER BY netuid, block_day, block_number DESC
    """), {"as_of": as_of}).mappings().all()

    score_rows = session.execute(text("""
        SELECT netuid, score_day, parabolic_score, flow_score, rn
        FROM (
            SELECT
                netuid,
                score_day,
                parabolic_score,
                flow_score,
                ROW_NUMBER() OVER (PARTITION BY netuid ORDER BY score_day DESC) AS rn
            FROM (
                SELECT netuid, score_day, parabolic_score, flow_score
                FROM (
                    SELECT
                        netuid,
                        ('2025-02-14'::date + (((block_number - 4920000) / 50400)::int * 50400 / 7200)) AS score_day,
                        parabolic_score,
                        flow_score,
                        ROW_NUMBER() OVER (
                            PARTITION BY
                                netuid,
                                ('2025-02-14'::date + (((block_number - 4920000) / 50400)::int * 50400 / 7200))
                            ORDER BY parabolic_score DESC NULLS LAST
                        ) AS checkpoint_rn
                    FROM subnet_scores
                    WHERE netuid != 0
                ) checkpoint_scores
                WHERE checkpoint_rn = 1
                  AND score_day <= CAST(:as_of AS date)
                  AND score_day >= CAST(:as_of AS date) - INTERVAL '90 days'
            ) weekly_scores
        ) ranked
        WHERE rn <= 2
        ORDER BY netuid, rn
    """), {"as_of": as_of}).mappings().all()

    name_rows = session.execute(text("SELECT netuid, name FROM subnets")).mappings().all()

    prices_by: dict[int, list[tuple[date, float]]] = {}
    reserves_by: dict[int, list[tuple[date, float]]] = {}
    scores_by: dict[int, list[ScoreSnapshot]] = {}
    names_by = {int(r["netuid"]): r["name"] for r in name_rows}

    for row in price_rows:
        prices_by.setdefault(int(row["netuid"]), []).append((row["block_day"], float(row["alpha_price_tao"])))
    for row in reserve_rows:
        reserves_by.setdefault(int(row["netuid"]), []).append((row["block_day"], float(row["tao_reserve"])))
    for row in score_rows:
        if row["parabolic_score"] is None or row["flow_score"] is None:
            continue
        scores_by.setdefault(int(row["netuid"]), []).append(ScoreSnapshot(
            score_day=row["score_day"],
            parabolic_score=float(row["parabolic_score"]),
            flow_score=float(row["flow_score"]),
        ))

    results: list[PromotedSignal] = []
    for netuid in set(prices_by) | set(reserves_by):
        score_pair = scores_by.get(netuid, [])
        signal = evaluate_promoted_signals(
            netuid=netuid,
            name=names_by.get(netuid),
            prices=prices_by.get(netuid, []),
            reserves=reserves_by.get(netuid, []),
            latest_score=score_pair[0] if len(score_pair) >= 1 else None,
            previous_score=score_pair[1] if len(score_pair) >= 2 else None,
        )
        if signal is not None:
            results.append(signal)

    order = {"A": 0, "B": 1, "C": 2, "C1": 3}
    results.sort(key=lambda s: (
        min((order.get(x, 9) for x in s.signals), default=9),
        -(s.parabolic_score or 0),
    ))
    return results


def load_promoted_scanner_signals(session) -> list[PromotedSignal]:
    return load_promoted_scanner_signals_as_of(session)


def to_position_signal_rows(signals: Iterable[PromotedSignal], insertable_only: bool = True) -> list[dict]:
    rows: list[dict] = []
    today = str(date.today())
    for signal in signals:
        labels = signal.insert_signals if insertable_only else signal.signals
        for label in labels:
            strategy = DB_STRATEGY[label]
            rows.append({
                "netuid": signal.netuid,
                "strategy": strategy,
                "entry_price": signal.price,
                "today": today,
                "size_tao": POSITION_SIZE_TAO[strategy],
            })
    return rows


def build_dry_run_report(session, limits: RiskLimits | None = None) -> DryRunReport:
    limits = limits or default_risk_limits()
    scanner_signals = load_promoted_scanner_signals(session)
    open_rows = session.execute(text("""
        SELECT id, strategy, netuid, entry_date, size_tao, pnl
        FROM backtest_trades
        WHERE status = 'Open'
    """)).mappings().all()
    open_by_key = {
        (str(row["strategy"]), int(row["netuid"])): row
        for row in open_rows
    }
    open_tao = sum(float(row["size_tao"] or 0) for row in open_rows)

    candidates: list[DryRunCandidate] = []
    by_strategy: dict[str, dict[str, float | int]] = {}
    projected_new_tao = 0.0
    projected_new_positions = 0
    risk_messages: list[str] = []

    for signal in scanner_signals:
        for label in signal.insert_signals:
            strategy = DB_STRATEGY[label]
            size_tao = POSITION_SIZE_TAO[strategy]
            open_row = open_by_key.get((strategy, signal.netuid))
            already_open = open_row is not None
            base_would_insert = not already_open
            risk_status = "already_open" if already_open else "approved"
            risk_reason: str | None = None
            would_insert = base_would_insert

            if base_would_insert:
                reasons: list[str] = []
                if projected_new_tao + size_tao > limits.max_new_tao:
                    reasons.append(f"new capital limit {limits.max_new_tao:.2f} TAO")
                if open_tao + projected_new_tao + size_tao > limits.max_total_open_tao:
                    reasons.append(f"total open limit {limits.max_total_open_tao:.2f} TAO")
                if projected_new_positions + 1 > limits.max_new_positions:
                    reasons.append(f"new position limit {limits.max_new_positions}")

                if reasons:
                    would_insert = False
                    risk_status = "blocked"
                    risk_reason = ", ".join(reasons)
                    risk_messages.append(f"{strategy} netuid={signal.netuid}: {risk_reason}")
                else:
                    projected_new_tao += size_tao
                    projected_new_positions += 1

            stats = by_strategy.setdefault(strategy, {
                "signals": 0,
                "already_open": 0,
                "would_insert": 0,
                "blocked_by_risk": 0,
                "required_tao": 0.0,
            })
            stats["signals"] = int(stats["signals"]) + 1
            if already_open:
                stats["already_open"] = int(stats["already_open"]) + 1
            if would_insert:
                stats["would_insert"] = int(stats["would_insert"]) + 1
                stats["required_tao"] = float(stats["required_tao"]) + size_tao
            if base_would_insert and not would_insert:
                stats["blocked_by_risk"] = int(stats["blocked_by_risk"]) + 1

            candidates.append(DryRunCandidate(
                netuid=signal.netuid,
                name=signal.name,
                strategy=strategy,
                scanner_label=label,
                entry_price=signal.price,
                size_tao=size_tao,
                already_open=already_open,
                would_insert=would_insert,
                risk_status=risk_status,
                risk_reason=risk_reason,
                approval_required=would_insert,
                open_trade_id=int(open_row["id"]) if open_row is not None else None,
                open_entry_date=str(open_row["entry_date"]) if open_row is not None else None,
                open_pnl_tao=float(open_row["pnl"]) if open_row is not None and open_row["pnl"] is not None else None,
                pchg7=signal.pchg7,
                rchg7=signal.rchg7,
                range30=signal.range30,
                price_pct_of_ath=signal.price_pct_of_ath,
                parabolic_score=signal.parabolic_score,
                flow_score=signal.flow_score,
                score_slope=signal.score_slope,
                days_active=signal.days_active,
            ))

    candidates.sort(key=lambda row: (
        not row.would_insert,
        row.strategy,
        row.netuid,
    ))

    would_insert_rows = sum(1 for c in candidates if c.would_insert)
    already_open_rows = sum(1 for c in candidates if c.already_open)
    blocked_by_risk_rows = sum(1 for c in candidates if c.risk_status == "blocked")
    required_tao = sum(c.size_tao for c in candidates if c.would_insert)
    return DryRunReport(
        total_signal_rows=len(candidates),
        already_open_rows=already_open_rows,
        would_insert_rows=would_insert_rows,
        blocked_by_risk_rows=blocked_by_risk_rows,
        required_tao=required_tao,
        open_tao=open_tao,
        risk_passed=blocked_by_risk_rows == 0,
        risk_messages=risk_messages,
        limits=limits,
        by_strategy=by_strategy,
        candidates=candidates,
    )
