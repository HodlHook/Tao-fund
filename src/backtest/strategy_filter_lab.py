"""Entry-filter experiments for weak strategy buckets.

Currently focused on N2 because its total P&L is positive but median return is
negative. The lab reconstructs entry-day features from pool/scores data and
tests simple filters without changing approved strategy generation.

Usage:
  DATABASE_URL=... python -m src.backtest.strategy_filter_lab --strategy N2
"""

from __future__ import annotations

import argparse
import math
from dataclasses import dataclass
from datetime import date
from itertools import product

import pandas as pd
from sqlalchemy import text

from src.backtest.robustness import ApprovalGate, Trade, calculate_robustness
from src.db.connection import get_session

OUTPUT_PATH = "data/backtest/n2_filter_lab.csv"


@dataclass(frozen=True)
class FeaturedTrade:
    trade: Trade
    price_chg_7d: float | None
    price_chg_14d: float | None
    price_chg_30d: float | None
    reserve_chg_7d: float | None
    reserve_chg_14d: float | None
    range_30d: float | None
    pool_tao: float | None
    parabolic_score: float | None
    flow_score: float | None
    score_slope: float | None


@dataclass(frozen=True)
class FilterSpec:
    label: str
    pchg7_min: float | None = None
    pchg7_max: float | None = None
    pchg30_max: float | None = None
    rchg7_min: float | None = None
    rchg14_min: float | None = None
    range30_max: float | None = None
    pool_max: float | None = None
    score_min: float | None = None
    flow_min: float | None = None
    score_slope_min: float | None = None


N2_V3_FILTER = FilterSpec(
    "N2-v3 promoted: 5<=p7<=50 p30<=50 score>=55",
    pchg7_min=5,
    pchg7_max=50,
    pchg30_max=50,
    score_min=55,
)


def _pct(now: float | None, old: float | None) -> float | None:
    if now is None or old is None or old <= 0:
        return None
    return (now - old) / old * 100


def _passes(value: float | None, minimum: float | None = None, maximum: float | None = None) -> bool:
    if minimum is None and maximum is None:
        return True
    if value is None:
        return False
    if minimum is not None and value < minimum:
        return False
    if maximum is not None and value > maximum:
        return False
    return True


def load_pool_daily() -> pd.DataFrame:
    sql = text("""
        SELECT DISTINCT ON (netuid, day)
            netuid,
            ('2025-02-14'::date + ((block_number - 4920000) / 7200)::int) AS day,
            alpha_price_tao,
            tao_reserve
        FROM subnet_pool_snapshots
        WHERE netuid != 0
          AND alpha_price_tao IS NOT NULL
          AND alpha_price_tao > 0
          AND tao_reserve IS NOT NULL
          AND tao_reserve > 0
        ORDER BY netuid, day, block_number DESC
    """)
    with get_session() as session:
        rows = session.execute(sql).mappings().all()
    df = pd.DataFrame(rows)
    if df.empty:
        return df
    df["day"] = pd.to_datetime(df["day"])
    df["alpha_price_tao"] = df["alpha_price_tao"].astype(float)
    df["tao_reserve"] = df["tao_reserve"].astype(float)
    return df.sort_values(["netuid", "day"])


def load_score_daily() -> pd.DataFrame:
    sql = text("""
        SELECT
            netuid,
            ('2025-02-14'::date + ((block_number - 4920000) / 7200)::int) AS day,
            parabolic_score,
            flow_score
        FROM subnet_scores
        WHERE netuid != 0
        ORDER BY netuid, block_number
    """)
    with get_session() as session:
        rows = session.execute(sql).mappings().all()
    df = pd.DataFrame(rows)
    if df.empty:
        return df
    df["day"] = pd.to_datetime(df["day"])
    df["parabolic_score"] = df["parabolic_score"].astype(float)
    df["flow_score"] = df["flow_score"].astype(float)
    df = df.sort_values(["netuid", "day"]).drop_duplicates(["netuid", "day"], keep="last")
    df["score_prev"] = df.groupby("netuid")["parabolic_score"].shift(1)
    df["score_slope"] = df["parabolic_score"] - df["score_prev"]
    return df


def load_strategy_trades(strategy: str) -> list[dict]:
    sql = text("""
        SELECT id, strategy, netuid, entry_date, size_tao, COALESCE(pnl, 0) AS pnl, status
        FROM backtest_trades
        WHERE strategy = :strategy
        ORDER BY entry_date, netuid
    """)
    with get_session() as session:
        return [dict(r) for r in session.execute(sql, {"strategy": strategy}).mappings().all()]


def _value_at_or_before(group: pd.DataFrame, entry_day: pd.Timestamp, column: str, days_back: int = 0) -> float | None:
    target = entry_day - pd.Timedelta(days=days_back)
    hist = group[group["day"] <= target]
    if hist.empty:
        return None
    value = hist.iloc[-1][column]
    return float(value) if pd.notna(value) else None


def build_featured_trades(strategy: str) -> list[FeaturedTrade]:
    pool = load_pool_daily()
    scores = load_score_daily()
    trades = load_strategy_trades(strategy)
    pool_groups = {int(n): g for n, g in pool.groupby("netuid")}
    score_groups = {int(n): g for n, g in scores.groupby("netuid")}

    featured: list[FeaturedTrade] = []
    for row in trades:
        netuid = int(row["netuid"])
        entry_day = pd.Timestamp(row["entry_date"])
        pool_group = pool_groups.get(netuid)
        score_group = score_groups.get(netuid)

        price_now = _value_at_or_before(pool_group, entry_day, "alpha_price_tao") if pool_group is not None else None
        reserve_now = _value_at_or_before(pool_group, entry_day, "tao_reserve") if pool_group is not None else None
        price_7 = _value_at_or_before(pool_group, entry_day, "alpha_price_tao", 7) if pool_group is not None else None
        price_14 = _value_at_or_before(pool_group, entry_day, "alpha_price_tao", 14) if pool_group is not None else None
        price_30 = _value_at_or_before(pool_group, entry_day, "alpha_price_tao", 30) if pool_group is not None else None
        reserve_7 = _value_at_or_before(pool_group, entry_day, "tao_reserve", 7) if pool_group is not None else None
        reserve_14 = _value_at_or_before(pool_group, entry_day, "tao_reserve", 14) if pool_group is not None else None

        range_30d = None
        if pool_group is not None:
            window = pool_group[(pool_group["day"] < entry_day) & (pool_group["day"] >= entry_day - pd.Timedelta(days=30))]
            if len(window) >= 7:
                low = float(window["alpha_price_tao"].min())
                high = float(window["alpha_price_tao"].max())
                range_30d = _pct(high, low)

        parabolic_score = None
        flow_score = None
        score_slope = None
        if score_group is not None:
            score_hist = score_group[score_group["day"] <= entry_day]
            if not score_hist.empty:
                score_row = score_hist.iloc[-1]
                parabolic_score = float(score_row["parabolic_score"])
                flow_score = float(score_row["flow_score"])
                score_slope = float(score_row["score_slope"]) if pd.notna(score_row["score_slope"]) else None

        trade = Trade(
            strategy=strategy,
            netuid=netuid,
            entry_date=row["entry_date"],
            size_tao=float(row["size_tao"] or 0),
            pnl_tao=float(row["pnl"] or 0),
            status=row["status"],
        )
        featured.append(FeaturedTrade(
            trade=trade,
            price_chg_7d=_pct(price_now, price_7),
            price_chg_14d=_pct(price_now, price_14),
            price_chg_30d=_pct(price_now, price_30),
            reserve_chg_7d=_pct(reserve_now, reserve_7),
            reserve_chg_14d=_pct(reserve_now, reserve_14),
            range_30d=range_30d,
            pool_tao=reserve_now,
            parabolic_score=parabolic_score,
            flow_score=flow_score,
            score_slope=score_slope,
        ))
    return featured


def apply_filter(rows: list[FeaturedTrade], spec: FilterSpec) -> list[Trade]:
    out: list[Trade] = []
    for row in rows:
        if not _passes(row.price_chg_7d, spec.pchg7_min, spec.pchg7_max):
            continue
        if not _passes(row.price_chg_30d, None, spec.pchg30_max):
            continue
        if not _passes(row.reserve_chg_7d, spec.rchg7_min, None):
            continue
        if not _passes(row.reserve_chg_14d, spec.rchg14_min, None):
            continue
        if not _passes(row.range_30d, None, spec.range30_max):
            continue
        if not _passes(row.pool_tao, None, spec.pool_max):
            continue
        if not _passes(row.parabolic_score, spec.score_min, None):
            continue
        if not _passes(row.flow_score, spec.flow_min, None):
            continue
        if not _passes(row.score_slope, spec.score_slope_min, None):
            continue
        out.append(row.trade)
    return out


def trade_key(trade: Trade) -> tuple[str, int, date | None]:
    return (trade.strategy, trade.netuid, trade.entry_date)


def filtered_trade_keys(strategy: str, spec: FilterSpec) -> set[tuple[str, int, date | None]]:
    return {trade_key(trade) for trade in apply_filter(build_featured_trades(strategy), spec)}


def candidate_filters() -> list[FilterSpec]:
    specs = [
        N2_V3_FILTER,
        FilterSpec("base"),
        FilterSpec("no chase: p7<=50", pchg7_max=50),
        FilterSpec("early momentum: 0<=p7<=50", pchg7_min=0, pchg7_max=50),
        FilterSpec("confirmed momentum: 5<=p7<=75", pchg7_min=5, pchg7_max=75),
        FilterSpec("30d not overextended <=50", pchg30_max=50),
        FilterSpec("pool growing r7>=5", rchg7_min=5),
        FilterSpec("pool growing r14>=5", rchg14_min=5),
        FilterSpec("compressed range <=50", range30_max=50),
        FilterSpec("score>=55", score_min=55),
        FilterSpec("flow>=65", flow_min=65),
        FilterSpec("slope>=3", score_slope_min=3),
        FilterSpec("combo quality", pchg7_min=0, pchg7_max=75, pchg30_max=100, rchg7_min=0, score_min=52),
    ]

    for p7_min, p7_max, p30_max, r7_min, score_min, flow_min in product(
        [None, 0, 5],
        [50, 75, 100],
        [50, 100, 200],
        [None, 0, 5],
        [None, 52, 55],
        [None, 65],
    ):
        label = (
            f"grid p7>={p7_min if p7_min is not None else '-inf'} "
            f"p7<={p7_max} p30<={p30_max} r7>={r7_min if r7_min is not None else '-inf'} "
            f"score>={score_min if score_min is not None else '-inf'} flow>={flow_min if flow_min is not None else '-inf'}"
        )
        specs.append(FilterSpec(label, p7_min, p7_max, p30_max, r7_min, None, None, None, score_min, flow_min))
    return specs


def run(strategy: str = "N2", min_trades: int = 40, limit: int = 20) -> list[dict]:
    rows = build_featured_trades(strategy)
    gate = ApprovalGate(min_trades=min_trades, min_profit_factor=1.5, allow_negative_median=False)
    results: list[dict] = []
    seen: set[tuple] = set()
    for spec in candidate_filters():
        key = (
            spec.pchg7_min, spec.pchg7_max, spec.pchg30_max, spec.rchg7_min,
            spec.rchg14_min, spec.range30_max, spec.pool_max, spec.score_min,
            spec.flow_min, spec.score_slope_min,
        )
        if key in seen:
            continue
        seen.add(key)
        trades = apply_filter(rows, spec)
        if len(trades) < min_trades:
            continue
        m = calculate_robustness(strategy, trades, gate)
        results.append({
            "label": spec.label,
            "trades": m.trades,
            "pnl": m.total_pnl_tao,
            "closed_pnl": m.closed_pnl_tao,
            "win_rate": m.win_rate_pct,
            "median": m.median_return_pct,
            "pf": m.profit_factor,
            "top1": m.top1_share_pct,
            "ex_top1": m.pnl_ex_top1_tao,
            "ex_top5": m.pnl_ex_top5_tao,
            "approved": m.approved_core,
            "failures": ",".join(m.gate_failures),
        })

    def sort_key(row: dict) -> tuple:
        return (
            1 if row["approved"] else 0,
            row["median"] if row["median"] is not None else -999,
            row["ex_top1"],
            row["pnl"],
        )

    results.sort(key=sort_key, reverse=True)
    print(f"\n{strategy} ENTRY FILTER LAB")
    print("label trades pnl closed win% median% pf top1% ex_top1 ex_top5 gate")
    for row in results[:limit]:
        print(
            f"{row['label'][:62]:<62} {row['trades']:>5} "
            f"{row['pnl']:>+8.2f} {row['closed_pnl']:>+8.2f} "
            f"{(row['win_rate'] or 0):>5.1f} {(row['median'] or 0):>7.1f} "
            f"{(row['pf'] or 0):>5.2f} {(row['top1'] or 0):>6.1f} "
            f"{row['ex_top1']:>+8.2f} {row['ex_top5']:>+8.2f} "
            f"{'PASS' if row['approved'] else row['failures']}"
        )
    pd.DataFrame(results).to_csv(OUTPUT_PATH, index=False)
    print(f"\nSaved full results to {OUTPUT_PATH}")
    return results


def main() -> None:
    parser = argparse.ArgumentParser(description="Entry filter lab for weak backtest buckets")
    parser.add_argument("--strategy", default="N2")
    parser.add_argument("--min-trades", type=int, default=40)
    parser.add_argument("--limit", type=int, default=20)
    args = parser.parse_args()
    run(strategy=args.strategy, min_trades=args.min_trades, limit=args.limit)


if __name__ == "__main__":
    main()
