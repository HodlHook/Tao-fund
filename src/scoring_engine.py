"""
Parabolic Scoring Engine — Phase 2

Reads raw snapshots from the DB and writes composite scores to subnet_scores.

Scoring model (starting weights — validated/tuned by backtesting):
  Flow score      40%  (net TAO inflows: momentum, acceleration, sustainability)
  Liquidity score 35%  (pool size, trend, slippage / price impact)
  Quality score   25%  (emission share, miner count, deregistration safety)

All sub-scores are percentile-ranked across the current subnet universe (0-100).
Percentile ranking means scores are always relative — the best subnet scores 100,
the worst scores 0 — and thresholds don't need manual tuning as the ecosystem grows.

Usage:
    # Score all subnets at the latest block (called by orchestrator)
    from src.scoring_engine import score_all_subnets
    with get_session() as session:
        count = score_all_subnets(session)

    # Score at a specific historical block (used by backtesting)
    count = score_all_subnets(session, as_of_block=5_500_000)
"""

from __future__ import annotations

import logging
import math
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session
from sqlalchemy.dialects.postgresql import insert as pg_insert

from src.db.models import SubnetScore

log = logging.getLogger(__name__)

# ── Scoring weights (sum to 1.0) ──────────────────────────────────────────────
# Calibrated via grid search (weight_optimizer.py) on full dTAO history.
# Validation set (Oct 2025 → Jan 2026): Sharpe 7.27, mean 30d return +57.5%
# Previous weights (40/35/25) scored Sharpe 5.19, +35.3% on same validation set.
#
# flow_ema_slope is NOT included here (0% weight). Empirical test across 415d:
#   adding slope>0 gate:   Sharpe 2.88 → 2.26  (111 → 87 trades, hurts)
#   adding slope crossing: Sharpe 2.88 → 2.19  (111 → 37 trades, hurts)
# EMA slope turns positive too late — the early move is already priced in.
# Stored in subnet_scores for analytics/monitoring only; not a scoring input.
WEIGHT_FLOW      = 0.15
WEIGHT_LIQUIDITY = 0.65
WEIGHT_QUALITY   = 0.20

# ── Sub-component weights within each tier ───────────────────────────────────
FLOW_W_MOMENTUM      = 0.40
FLOW_W_ACCELERATION  = 0.35
FLOW_W_SUSTAINABILITY = 0.25

LIQ_W_SIZE_PREMIUM   = 0.50
LIQ_W_TREND          = 0.30
LIQ_W_SLIPPAGE       = 0.20

QUAL_W_ROOT_PROP     = 0.40   # inverted root_prop: low root % = more independent validators
QUAL_W_ALPHA_PART    = 0.35   # alpha_reserve: more alpha = more participation
QUAL_W_DEREG_SAFETY  = 0.25   # pruning_rank: distance from deregistration


def _percentile_rank(values: list[float | None]) -> list[float]:
    """
    Convert a list of raw values to percentile ranks 0-100.
    None values get score 0. Ties share the same rank.
    """
    n = len(values)
    if n == 0:
        return []

    # Replace None with -inf so they rank last
    safe = [(v if v is not None else float("-inf")) for v in values]
    sorted_vals = sorted(set(safe))
    rank_map = {v: (sorted_vals.index(v) / max(len(sorted_vals) - 1, 1)) * 100
                for v in sorted_vals}
    return [rank_map[v] for v in safe]


def _inv_percentile_rank(values: list[float | None]) -> list[float]:
    """Inverted percentile rank — smaller value = higher score (e.g. pool size)."""
    ranks = _percentile_rank(values)
    return [100.0 - r for r in ranks]


def _get_latest_pool_snapshots(session: Session, as_of_block: int | None) -> list[dict]:
    """Latest pool snapshot per netuid (at or before as_of_block)."""
    raw_sql = f"""
        SELECT DISTINCT ON (netuid)
            netuid, block_number,
            tao_reserve, alpha_price_tao,
            slippage_1k_tao, slippage_10k_tao,
            root_prop, alpha_reserve,
            net_tao_flow_24h
        FROM subnet_pool_snapshots
        WHERE tao_reserve IS NOT NULL
        {'AND block_number <= ' + str(as_of_block) if as_of_block else ''}
        ORDER BY netuid, block_number DESC
    """
    rows = session.execute(text(raw_sql)).mappings().all()
    return [dict(r) for r in rows]


def _get_historical_reserves(
    session: Session, as_of_block: int | None, days_ago: int
) -> dict[int, float]:
    """
    tao_reserve per netuid from approximately N days ago.
    Used to compute net TAO flows as reserve deltas.
    """
    blocks_per_day = 7200
    window = days_ago * blocks_per_day
    if as_of_block:
        target_block = as_of_block - window
        block_clause = f"AND block_number <= {target_block}"
    else:
        block_clause = f"AND block_number <= (SELECT MAX(block_number) FROM subnet_pool_snapshots) - {window}"

    raw_sql = f"""
        SELECT DISTINCT ON (netuid)
            netuid, tao_reserve
        FROM subnet_pool_snapshots
        WHERE tao_reserve IS NOT NULL
        {block_clause}
        ORDER BY netuid, block_number DESC
    """
    rows = session.execute(text(raw_sql)).mappings().all()
    return {r["netuid"]: float(r["tao_reserve"]) for r in rows}


def _get_30d_avg_reserves(session: Session, as_of_block: int | None) -> dict[int, float]:
    """Average tao_reserve per netuid over the last ~30 days (≈216,000 blocks)."""
    window = 216_000  # 30 days × 7200 blocks/day
    if as_of_block:
        from_block = as_of_block - window
        block_filter = f"AND block_number BETWEEN {from_block} AND {as_of_block}"
    else:
        block_filter = f"AND block_number >= (SELECT MAX(block_number) FROM subnet_pool_snapshots) - {window}"

    sql = text(f"""
        SELECT netuid, AVG(tao_reserve) as avg_reserve
        FROM subnet_pool_snapshots
        WHERE tao_reserve IS NOT NULL
        {block_filter}
        GROUP BY netuid
    """)
    rows = session.execute(sql).mappings().all()
    return {r["netuid"]: float(r["avg_reserve"]) for r in rows}


def _get_latest_emissions(session: Session, as_of_block: int | None) -> list[dict]:
    """Latest emission snapshot per netuid."""
    block_filter = f"AND block_number <= {as_of_block}" if as_of_block else ""
    sql = text(f"""
        SELECT DISTINCT ON (netuid)
            netuid, block_number,
            emission_share, emission_tao_per_day,
            validator_count, miner_count
        FROM subnet_emission_snapshots
        {block_filter.replace('AND', 'WHERE', 1) if block_filter else ''}
        ORDER BY netuid, block_number DESC
    """)
    # Fix WHERE vs AND
    raw_sql = f"""
        SELECT DISTINCT ON (netuid)
            netuid, block_number,
            emission_share, emission_tao_per_day,
            validator_count, miner_count
        FROM subnet_emission_snapshots
        {'WHERE block_number <= ' + str(as_of_block) if as_of_block else ''}
        ORDER BY netuid, block_number DESC
    """
    rows = session.execute(text(raw_sql)).mappings().all()
    return [dict(r) for r in rows]


def _get_emission_yields(
    session: Session, as_of_block: int | None
) -> dict[int, dict]:
    """
    Trailing annualised APY per netuid, computed from emission history.

    Formula: avg(emission_tao_per_day over window) × 365 / tao_reserve × 100

    emission_tao_per_day is the daily TAO-equivalent emission already stored by
    the ingestion pipeline.  tao_reserve is the current pool depth (TAO staked).

    Returns: {netuid: {"yield_7d": float|None, "yield_30d": float|None}}
    """
    blocks_per_day = 7_200
    if as_of_block:
        max_block_clause = f"AND block_number <= {as_of_block}"
        from_7d  = as_of_block - 7  * blocks_per_day
        from_30d = as_of_block - 30 * blocks_per_day
    else:
        max_block_clause = ""
        from_7d_expr  = f"(SELECT MAX(block_number) FROM subnet_emission_snapshots) - {7  * blocks_per_day}"
        from_30d_expr = f"(SELECT MAX(block_number) FROM subnet_emission_snapshots) - {30 * blocks_per_day}"
        from_7d  = None
        from_30d = None

    def _window_sql(window_expr: str) -> str:
        return f"""
            SELECT netuid, AVG(emission_tao_per_day) AS avg_emission_day
            FROM subnet_emission_snapshots
            WHERE emission_tao_per_day IS NOT NULL
              {max_block_clause}
              AND block_number >= {window_expr}
            GROUP BY netuid
        """

    pool_sql = f"""
        SELECT DISTINCT ON (netuid) netuid, tao_reserve
        FROM subnet_pool_snapshots
        WHERE tao_reserve IS NOT NULL AND tao_reserve > 0
        {'AND block_number <= ' + str(as_of_block) if as_of_block else ''}
        ORDER BY netuid, block_number DESC
    """

    if as_of_block:
        w7_sql  = _window_sql(str(from_7d))
        w30_sql = _window_sql(str(from_30d))
    else:
        w7_sql  = _window_sql(from_7d_expr)
        w30_sql = _window_sql(from_30d_expr)

    pool_rows = session.execute(text(pool_sql)).mappings().all()
    pool_map  = {r["netuid"]: float(r["tao_reserve"]) for r in pool_rows}

    e7_rows  = session.execute(text(w7_sql)).mappings().all()
    e30_rows = session.execute(text(w30_sql)).mappings().all()

    e7_map  = {r["netuid"]: float(r["avg_emission_day"]) for r in e7_rows if r["avg_emission_day"]}
    e30_map = {r["netuid"]: float(r["avg_emission_day"]) for r in e30_rows if r["avg_emission_day"]}

    result: dict[int, dict] = {}
    for netuid, reserve in pool_map.items():
        y7  = (e7_map[netuid]  * 365 / reserve * 100) if netuid in e7_map  else None
        y30 = (e30_map[netuid] * 365 / reserve * 100) if netuid in e30_map else None
        result[netuid] = {"yield_7d": y7, "yield_30d": y30}

    return result


_EMA_HALF_LIFE_DAYS = 30          # Taoflow model: 30-day half-life
_EMA_ALPHA = 1.0 - math.exp(-math.log(2) / _EMA_HALF_LIFE_DAYS)  # ≈ 0.02286 per day
_EMA_LOOKBACK_DAYS = 90           # warm-up window for EMA (3× half-life)


def _compute_flow_emas(
    session: Session, as_of_block: int | None
) -> dict[int, dict]:
    """
    Compute 30-day half-life EMA of net daily TAO inflow per subnet.

    Flow proxy: day-over-day change in tao_reserve (fully backfilled, 415 days).
    Positive delta = TAO flowed in; negative = TAO flowed out.

    Uses one sample per calendar day (latest snapshot of each day).
    Returns per-netuid:
        ema   — current EMA value (TAO/day smoothed net inflow)
        slope — (ema_now - ema_7d_ago) / 7, positive = accelerating inflows
    """
    blocks_per_day = 7_200
    if as_of_block:
        from_block = as_of_block - _EMA_LOOKBACK_DAYS * blocks_per_day
        block_filter = f"AND block_number BETWEEN {from_block} AND {as_of_block}"
    else:
        block_filter = (
            f"AND block_number >= "
            f"(SELECT MAX(block_number) FROM subnet_pool_snapshots) "
            f"- {_EMA_LOOKBACK_DAYS * blocks_per_day}"
        )

    # One tao_reserve per calendar day (last snapshot of each day)
    sql = text(f"""
        SELECT DISTINCT ON (netuid, day)
            netuid,
            ('2025-02-14'::date + ((block_number - 4920000) / 7200)::int) AS day,
            tao_reserve
        FROM subnet_pool_snapshots
        WHERE tao_reserve IS NOT NULL AND tao_reserve > 0
          {block_filter}
        ORDER BY netuid, day, block_number DESC
    """)

    rows = session.execute(sql).fetchall()

    # Group by netuid
    daily_by_netuid: dict[int, list[tuple[str, float]]] = defaultdict(list)
    for row in rows:
        daily_by_netuid[row.netuid].append((str(row.day), float(row.tao_reserve)))

    result: dict[int, dict] = {}
    for netuid, daily in daily_by_netuid.items():
        daily.sort(key=lambda x: x[0])

        if len(daily) < 2:
            continue

        # Convert reserves to daily flow deltas (reserve[i] - reserve[i-1])
        flows = [
            daily[i][1] - daily[i - 1][1]
            for i in range(1, len(daily))
        ]

        if not flows:
            continue

        # Apply EMA over flow deltas
        ema_series: list[float] = [flows[0]]
        for f in flows[1:]:
            ema_series.append(_EMA_ALPHA * f + (1.0 - _EMA_ALPHA) * ema_series[-1])

        current_ema = ema_series[-1]

        # Slope: 7-day slope if we have enough points, otherwise 1-day
        if len(ema_series) >= 8:
            slope = (current_ema - ema_series[-8]) / 7.0
        elif len(ema_series) >= 2:
            slope = current_ema - ema_series[-2]   # single-day change
        else:
            slope = None

        result[netuid] = {"ema": current_ema, "slope": slope}

    return result


def _get_latest_deregistration(session: Session, as_of_block: int | None) -> dict[int, dict]:
    """Latest deregistration snapshot per netuid."""
    raw_sql = f"""
        SELECT DISTINCT ON (netuid)
            netuid, deregistration_rank, total_subnets
        FROM deregistration_snapshots
        {'WHERE block_number <= ' + str(as_of_block) if as_of_block else ''}
        ORDER BY netuid, block_number DESC
    """
    rows = session.execute(text(raw_sql)).mappings().all()
    return {r["netuid"]: dict(r) for r in rows}


def _f(val: Any) -> float | None:
    try:
        return float(val) if val is not None else None
    except (TypeError, ValueError):
        return None


def _get_vtrust_aggregates(session: Session) -> dict[int, dict]:
    """
    Latest vtrust aggregates per subnet from metagraph_snapshots.
    Returns {netuid: {vtrust_avg, vtrust_median, validator_count, miner_count}}.
    Only populated for subnets that have been ingested this epoch.
    """
    sql = text("""
        WITH latest_block AS (
            SELECT netuid, MAX(block_number) AS max_block
            FROM metagraph_snapshots
            GROUP BY netuid
        )
        SELECT
            m.netuid,
            AVG(m.vtrust)    FILTER (WHERE m.validator_permit AND m.active) AS vtrust_avg,
            PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY m.vtrust)
                             FILTER (WHERE m.validator_permit AND m.active) AS vtrust_median,
            COUNT(*)         FILTER (WHERE m.validator_permit AND m.active) AS validator_count,
            COUNT(*)         FILTER (WHERE NOT m.validator_permit AND m.active) AS miner_count
        FROM metagraph_snapshots m
        JOIN latest_block lb ON lb.netuid = m.netuid AND lb.max_block = m.block_number
        WHERE m.vtrust IS NOT NULL
        GROUP BY m.netuid
    """)
    rows = session.execute(sql).fetchall()
    return {
        row.netuid: {
            "vtrust_avg":    float(row.vtrust_avg)    if row.vtrust_avg    is not None else None,
            "vtrust_median": float(row.vtrust_median) if row.vtrust_median is not None else None,
            "validator_count": int(row.validator_count) if row.validator_count else 0,
            "miner_count":     int(row.miner_count)     if row.miner_count     else 0,
        }
        for row in rows
    }


def _get_reg_cost_trends(session: Session) -> dict[int, float]:
    """
    Compute registration cost trend per subnet.

    trend = (current_cost - avg_30d_cost) / avg_30d_cost * 100
    Positive = cost rising (increasing demand for slot) = quality signal.
    Returns {} if no snapshot data available yet.
    """
    sql = text("""
        WITH ranked AS (
            SELECT netuid, reg_cost_tao,
                   ROW_NUMBER() OVER (PARTITION BY netuid ORDER BY block_number DESC) AS rn,
                   AVG(reg_cost_tao) OVER (
                       PARTITION BY netuid
                       ORDER BY block_number DESC
                       ROWS BETWEEN CURRENT ROW AND 29 FOLLOWING
                   ) AS avg_30d
            FROM subnet_reg_cost_snapshots
            WHERE reg_cost_tao IS NOT NULL AND reg_cost_tao > 0
        )
        SELECT netuid, reg_cost_tao AS current_cost, avg_30d
        FROM ranked
        WHERE rn = 1
    """)
    rows = session.execute(sql).fetchall()
    result: dict[int, float] = {}
    for row in rows:
        if row.avg_30d and float(row.avg_30d) > 0:
            trend = (float(row.current_cost) - float(row.avg_30d)) / float(row.avg_30d) * 100.0
            result[row.netuid] = round(trend, 4)
    return result


def score_all_subnets(
    session: Session,
    as_of_block: int | None = None,
    flow_weight: float = WEIGHT_FLOW,
    liquidity_weight: float = WEIGHT_LIQUIDITY,
    quality_weight: float = WEIGHT_QUALITY,
) -> int:
    """
    Compute parabolic scores for all subnets and write to subnet_scores.

    as_of_block: if set, only use data at or before this block (for backtesting).
                 If None, uses the latest available data.
    flow/liquidity/quality_weight: tunable for grid search.

    Returns number of rows written.
    """
    now = datetime.now(timezone.utc)

    # ── Fetch raw data ────────────────────────────────────────────────────────
    pool_rows = _get_latest_pool_snapshots(session, as_of_block)
    if not pool_rows:
        log.warning("No pool snapshots found — skipping scoring run")
        return 0

    # Historical reserves for net flow computation
    reserves_1d  = _get_historical_reserves(session, as_of_block, days_ago=1)
    reserves_7d  = _get_historical_reserves(session, as_of_block, days_ago=7)
    reserves_30d = _get_historical_reserves(session, as_of_block, days_ago=30)
    avg_reserves = _get_30d_avg_reserves(session, as_of_block)
    emission_rows = _get_latest_emissions(session, as_of_block)
    dereg_map = _get_latest_deregistration(session, as_of_block)

    # Phase 4 — Yield data
    yield_map = _get_emission_yields(session, as_of_block)

    # Phase 4 — Taoflow EMA
    ema_map = _compute_flow_emas(session, as_of_block)

    # Phase 5 — vtrust aggregates from metagraph (only when not backtesting)
    vtrust_map = _get_vtrust_aggregates(session) if as_of_block is None else {}

    # Phase 8 — registration cost trend (only when not backtesting)
    reg_cost_trend_map = _get_reg_cost_trends(session) if as_of_block is None else {}

    emission_map = {r["netuid"]: r for r in emission_rows}

    netuids = [r["netuid"] for r in pool_rows]

    # ── Extract raw signal vectors (one value per subnet) ─────────────────────

    # Net TAO flows = change in tao_reserve over window
    # Positive = TAO flowed IN (bullish), Negative = TAO flowed OUT (bearish)
    flow_30d = []
    flow_7d  = []
    flow_24h = []
    for r in pool_rows:
        nid = r["netuid"]
        cur = _f(r["tao_reserve"])
        flow_30d.append((cur - reserves_30d[nid]) if cur and nid in reserves_30d else None)
        flow_7d.append( (cur - reserves_7d[nid])  if cur and nid in reserves_7d  else None)
        # 24h: prefer computed reserve delta; fall back to TaoStats buy-sell volume
        computed_24h = (cur - reserves_1d[nid]) if cur and nid in reserves_1d else None
        ts_24h = _f(r.get("net_tao_flow_24h"))
        flow_24h.append(computed_24h if computed_24h is not None else ts_24h)

    # Flow acceleration: daily rate this week vs daily rate this month
    accel_raw = []
    for f7, f30 in zip(flow_7d, flow_30d):
        if f7 is not None and f30 is not None:
            accel_raw.append(f7 / 7.0 - f30 / 30.0)
        else:
            accel_raw.append(None)

    # Flow sustainability: all three windows agree on direction
    sustain_raw = []
    for f24, f7, f30 in zip(flow_24h, flow_7d, flow_30d):
        signs = [
            1 if (v or 0) > 0 else (-1 if (v or 0) < 0 else 0)
            for v in [f24, f7, f30] if v is not None
        ]
        if len(signs) >= 2 and len(set(signs)) == 1 and signs[0] != 0:
            sustain_raw.append(abs(f30 or 0))
        elif len(signs) >= 2 and signs.count(1) > signs.count(-1):
            sustain_raw.append(abs(f30 or 0) * 0.5)
        else:
            sustain_raw.append(None)

    # Liquidity signals
    tao_reserves  = [_f(r["tao_reserve"])    for r in pool_rows]
    slippage_1k   = [_f(r["slippage_1k_tao"]) for r in pool_rows]

    # Liquidity trend: (current - 30d_avg) / 30d_avg
    liq_trend_raw = []
    for r in pool_rows:
        cur = _f(r["tao_reserve"])
        avg = avg_reserves.get(r["netuid"])
        if cur is not None and avg and avg > 0:
            liq_trend_raw.append((cur - avg) / avg)
        else:
            liq_trend_raw.append(None)

    # Quality signals — use pool data since emission_share is equal for all subnets
    # root_prop: proportion of stake from root network (lower = more independent validators = better)
    root_props = [_f(r.get("root_prop")) for r in pool_rows]
    # alpha_reserve: total alpha in the pool (more = greater participation / minting activity)
    alpha_reserves = [_f(r.get("alpha_reserve")) for r in pool_rows]

    # Deregistration safety: higher rank = closer to dereg = lower safety
    dereg_ranks = []
    for nid in netuids:
        d = dereg_map.get(nid, {})
        rank = _f(d.get("deregistration_rank"))
        total = _f(d.get("total_subnets")) or 129
        if rank is not None:
            # Safety = 1 - (rank / total). Rank 1 = most at risk = low safety
            dereg_ranks.append(1.0 - (rank / total))
        else:
            dereg_ranks.append(None)

    # ── Percentile-rank all signals ───────────────────────────────────────────
    pr_flow_momentum     = _percentile_rank(flow_30d)
    pr_flow_accel        = _percentile_rank(accel_raw)
    pr_flow_sustain      = _percentile_rank(sustain_raw)

    pr_size_premium      = _inv_percentile_rank(tao_reserves)   # small pool = high score
    pr_liq_trend         = _percentile_rank(liq_trend_raw)
    pr_slippage          = _percentile_rank(slippage_1k)         # high slippage = more impact

    pr_root_prop         = _inv_percentile_rank(root_props)   # low root_prop = high score
    pr_alpha_part        = _percentile_rank(alpha_reserves)
    pr_dereg_safety      = _percentile_rank(dereg_ranks)

    # ── Combine into tier scores ──────────────────────────────────────────────
    count = 0

    for i, (netuid, pool_row) in enumerate(zip(netuids, pool_rows)):
        block = pool_row["block_number"]

        flow_score = (
            pr_flow_momentum[i]  * FLOW_W_MOMENTUM +
            pr_flow_accel[i]     * FLOW_W_ACCELERATION +
            pr_flow_sustain[i]   * FLOW_W_SUSTAINABILITY
        )

        liq_score = (
            pr_size_premium[i]   * LIQ_W_SIZE_PREMIUM +
            pr_liq_trend[i]      * LIQ_W_TREND +
            pr_slippage[i]       * LIQ_W_SLIPPAGE
        )

        # ── Phase 5: vtrust — upgrade Quality score when data is available ───
        vt = vtrust_map.get(netuid, {})
        vtrust_avg    = vt.get("vtrust_avg")
        vtrust_median = vt.get("vtrust_median")
        meta_validators = vt.get("validator_count")
        meta_miners     = vt.get("miner_count")

        qual_score = (
            pr_root_prop[i]      * QUAL_W_ROOT_PROP +
            pr_alpha_part[i]     * QUAL_W_ALPHA_PART +
            pr_dereg_safety[i]   * QUAL_W_DEREG_SAFETY
        )

        # Phase 5: if vtrust data is available, replace the root_prop proxy
        # with direct vtrust (scaled 0-100). vtrust < 0.3 is a quality penalty.
        if vtrust_avg is not None:
            vtrust_score = vtrust_avg * 100.0  # vtrust is 0-1, scale to 0-100
            qual_score = (
                vtrust_score         * QUAL_W_ROOT_PROP +
                pr_alpha_part[i]     * QUAL_W_ALPHA_PART +
                pr_dereg_safety[i]   * QUAL_W_DEREG_SAFETY
            )
            # Hard quality penalty: vtrust < 0.3 = validators are copying weights
            if vtrust_avg < 0.3:
                qual_score *= 0.5

        parabolic = (
            flow_score    * flow_weight +
            liq_score     * liquidity_weight +
            qual_score    * quality_weight
        )
        parabolic = max(0.0, min(100.0, parabolic))

        # ── Phase 4: Yield ────────────────────────────────────────────────────
        y = yield_map.get(netuid, {})
        yield_7d  = y.get("yield_7d")
        yield_30d = y.get("yield_30d")

        # Yield-adjusted score: parabolic × (1 + bonus)
        # Bonus = clip(APY_30d / 100, 0, 0.5) → max +50% boost for 50%+ APY subnet
        if yield_30d is not None and yield_30d > 0:
            yield_bonus = min(yield_30d / 100.0, 0.5)
            yield_adj = round(parabolic * (1.0 + yield_bonus), 3)
        else:
            yield_adj = round(parabolic, 3)

        # ── Phase 4: Taoflow EMA (analytics only — not used in parabolic_score) ─
        em = ema_map.get(netuid, {})
        flow_ema_30d   = em.get("ema")
        flow_ema_slope = em.get("slope")

        # ── Phase 8: registration cost trend ─────────────────────────────────
        reg_cost_trend = reg_cost_trend_map.get(netuid)  # % change vs 30d avg

        # Rank is set after all scores computed — placeholder for now
        stmt = (
            pg_insert(SubnetScore)
            .values(
                netuid=netuid,
                block_number=block,
                parabolic_score=round(parabolic, 3),
                flow_score=round(flow_score, 3),
                flow_momentum=round(pr_flow_momentum[i], 3),
                flow_acceleration=round(pr_flow_accel[i], 3),
                flow_sustainability=round(pr_flow_sustain[i], 3),
                liquidity_score=round(liq_score, 3),
                size_premium=round(pr_size_premium[i], 3),
                liquidity_trend=round(pr_liq_trend[i], 3),
                slippage_score=round(pr_slippage[i], 3),
                quality_score=round(qual_score, 3),
                emission_yield_score=round(pr_root_prop[i], 3),
                momentum_score=round(pr_alpha_part[i], 3),
                deregistration_risk_score=round(pr_dereg_safety[i], 3),
                concentration_risk_flag=False,
                emission_yield_7d=round(yield_7d, 4) if yield_7d is not None else None,
                emission_yield_30d=round(yield_30d, 4) if yield_30d is not None else None,
                yield_adjusted_score=yield_adj,
                flow_ema_30d=round(flow_ema_30d, 6) if flow_ema_30d is not None else None,
                flow_ema_slope=round(flow_ema_slope, 6) if flow_ema_slope is not None else None,
                vtrust_avg=round(vtrust_avg, 6) if vtrust_avg is not None else None,
                vtrust_median=round(vtrust_median, 6) if vtrust_median is not None else None,
                metagraph_validators=meta_validators,
                metagraph_miners=meta_miners,
                reg_cost_trend=reg_cost_trend,
                scored_at=now,
            )
            .on_conflict_do_update(
                constraint="uq_ss_netuid_block",
                set_={
                    "parabolic_score": round(parabolic, 3),
                    "flow_score": round(flow_score, 3),
                    "flow_momentum": round(pr_flow_momentum[i], 3),
                    "flow_acceleration": round(pr_flow_accel[i], 3),
                    "flow_sustainability": round(pr_flow_sustain[i], 3),
                    "liquidity_score": round(liq_score, 3),
                    "size_premium": round(pr_size_premium[i], 3),
                    "liquidity_trend": round(pr_liq_trend[i], 3),
                    "slippage_score": round(pr_slippage[i], 3),
                    "quality_score": round(qual_score, 3),
                    "emission_yield_score": round(pr_root_prop[i], 3),
                    "momentum_score": round(pr_alpha_part[i], 3),
                    "deregistration_risk_score": round(pr_dereg_safety[i], 3),
                    "emission_yield_7d": round(yield_7d, 4) if yield_7d is not None else None,
                    "emission_yield_30d": round(yield_30d, 4) if yield_30d is not None else None,
                    "yield_adjusted_score": yield_adj,
                    "flow_ema_30d": round(flow_ema_30d, 6) if flow_ema_30d is not None else None,
                    "flow_ema_slope": round(flow_ema_slope, 6) if flow_ema_slope is not None else None,
                    "vtrust_avg": round(vtrust_avg, 6) if vtrust_avg is not None else None,
                    "vtrust_median": round(vtrust_median, 6) if vtrust_median is not None else None,
                    "metagraph_validators": meta_validators,
                    "metagraph_miners": meta_miners,
                    "reg_cost_trend": reg_cost_trend,
                    "scored_at": now,
                },
            )
        )
        session.execute(stmt)
        count += 1

    # ── Assign ranks after all rows inserted ──────────────────────────────────
    session.flush()
    session.execute(text("""
        UPDATE subnet_scores ss
        SET rank = r.rank
        FROM (
            SELECT id,
                   ROW_NUMBER() OVER (
                       PARTITION BY block_number
                       ORDER BY parabolic_score DESC
                   ) AS rank
            FROM subnet_scores
            WHERE scored_at >= NOW() - INTERVAL '10 minutes'
        ) r
        WHERE ss.id = r.id
    """))

    log.info("Scored %d subnets at block %s", count,
             pool_rows[0]["block_number"] if pool_rows else "?")
    return count
