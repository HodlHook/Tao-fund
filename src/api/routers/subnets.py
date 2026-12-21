from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query
from sqlalchemy import text

from src.api.schemas import (
    BacktestTradeOut,
    ChartResponse,
    ConsensusInfo,
    DeregistrationInfo,
    FloorPoint,
    FlowPoint,
    LeaderboardResponse,
    PricePoint,
    RotationEvent,
    RotationSummary,
    ScorePoint,
    SubnetDetail,
    SubnetMeta,
    SubnetNote,
    SubnetNoteCreate,
    SubnetNoteUpdate,
    SubnetScore,
    SubnetSummary,
    SubnetYield,
    SubnetValidatorYield,
    PoolState,
    TrailPoint,
    ValidatorInfo,
)
from src.db.connection import get_session
from src.scoring.consensus_detector import (
    get_all_consensus_signals,
    get_consensus_for_subnet,
)

router = APIRouter(prefix="/subnets")

_BLOCKS_PER_DAY  = 7_200
_BLOCKS_PER_WEEK = 7_200 * 7
_DTAO_LAUNCH_BLOCK = 4_920_000
_DTAO_LAUNCH_DATE  = "2025-02-14"


def _block_to_date(block: int) -> str:
    from datetime import date, timedelta
    days = (block - _DTAO_LAUNCH_BLOCK) // _BLOCKS_PER_DAY
    return str(date.fromisoformat(_DTAO_LAUNCH_DATE) + timedelta(days=days))


def _build_score_lookup(rows: list[dict]) -> dict[tuple[str, int], float]:
    result: dict[tuple[str, int], float] = {}
    for r in rows:
        block_number = int(r["block_number"])
        delta = block_number - _DTAO_LAUNCH_BLOCK
        checkpoint_block = _DTAO_LAUNCH_BLOCK + (delta // _BLOCKS_PER_WEEK) * _BLOCKS_PER_WEEK
        checkpoint_date = _block_to_date(checkpoint_block)
        key = (checkpoint_date, int(r["netuid"]))
        score = float(r["parabolic_score"] or 0.0)
        if key not in result or score > result[key]:
            result[key] = score
    return result


def _score_at_date(score_lookup: dict[tuple[str, int], float], target_date: str, netuid: int) -> float | None:
    from datetime import date, timedelta

    d = date.fromisoformat(target_date)
    for delta in range(14):
        key = (str(d - timedelta(days=delta)), netuid)
        if key in score_lookup:
            return score_lookup[key]
    return None


# ── Leaderboard ───────────────────────────────────────────────────────────────

@router.get("", response_model=LeaderboardResponse)
def leaderboard(
    limit: int = Query(default=50, le=200),
    offset: int = Query(default=0, ge=0),
):
    """
    Current subnet leaderboard ranked by parabolic score.
    Includes latest pool state and 7d/30d price changes.
    """
    sql = text("""
        WITH latest_scores AS (
            SELECT DISTINCT ON (ss.netuid)
                ss.netuid,
                ss.parabolic_score,
                ss.flow_score,
                ss.liquidity_score,
                ss.quality_score,
                ss.rank,
                ss.scored_at,
                ss.emission_yield_7d,
                ss.emission_yield_30d,
                ss.yield_adjusted_score,
                ss.flow_ema_30d,
                ss.flow_ema_slope,
                ss.vtrust_avg,
                ss.smart_money_exiting
            FROM subnet_scores ss
            WHERE ss.netuid != 0
            ORDER BY ss.netuid, ss.scored_at DESC
        ),
        latest_pool AS (
            SELECT DISTINCT ON (p.netuid)
                p.netuid,
                p.tao_reserve,
                p.alpha_price_tao,
                p.price_change_7d  AS ts_price_change_7d,
                p.price_change_30d AS ts_price_change_30d
            FROM subnet_pool_snapshots p
            WHERE p.netuid != 0
            ORDER BY p.netuid, p.block_number DESC
        ),
        pool_7d AS (
            SELECT DISTINCT ON (p.netuid)
                p.netuid,
                p.alpha_price_tao as price_7d_ago
            FROM subnet_pool_snapshots p
            WHERE p.netuid != 0
              AND p.block_number <= (SELECT MAX(block_number) FROM subnet_pool_snapshots) - :blocks_7d
            ORDER BY p.netuid, p.block_number DESC
        ),
        pool_30d AS (
            SELECT DISTINCT ON (p.netuid)
                p.netuid,
                p.alpha_price_tao as price_30d_ago
            FROM subnet_pool_snapshots p
            WHERE p.netuid != 0
              AND p.block_number <= (SELECT MAX(block_number) FROM subnet_pool_snapshots) - :blocks_30d
            ORDER BY p.netuid, p.block_number DESC
        ),
        rotation_counts AS (
            SELECT
                netuid,
                SUM(CASE WHEN direction = 'entering' AND alpha_rank <= 30 THEN 1 ELSE 0 END) AS sm_entering,
                SUM(CASE WHEN direction = 'exiting'  AND alpha_rank <= 30 THEN 1 ELSE 0 END) AS sm_exiting
            FROM validator_rotation_signals
            WHERE epoch_block >= (
                SELECT COALESCE(MAX(epoch_block), 0) FROM validator_rotation_signals
            ) - 7200 * 3
            GROUP BY netuid
        ),
        -- One record per (netuid, calendar day) using the latest score of that day
        daily_scores AS (
            SELECT DISTINCT ON (netuid, scored_at::date)
                netuid,
                scored_at::date AS score_date,
                (parabolic_score >= 55 AND flow_score >= 60) AS passing_a,
                (parabolic_score >= 50 AND flow_score >= 60) AS passing_b
            FROM subnet_scores
            WHERE netuid != 0 AND scored_at >= NOW() - INTERVAL '60 days'
            ORDER BY netuid, scored_at::date, scored_at DESC
        ),
        last_fail_a AS (
            SELECT netuid, MAX(score_date) AS last_fail_date
            FROM daily_scores WHERE NOT passing_a GROUP BY netuid
        ),
        entry_streak AS (
            SELECT d.netuid, MIN(d.score_date) AS streak_start
            FROM daily_scores d
            LEFT JOIN last_fail_a f ON f.netuid = d.netuid
            WHERE d.passing_a
              AND d.score_date > COALESCE(f.last_fail_date, '2000-01-01'::date)
            GROUP BY d.netuid
        ),
        last_fail_b AS (
            SELECT netuid, MAX(score_date) AS last_fail_date
            FROM daily_scores WHERE NOT passing_b GROUP BY netuid
        ),
        entry_streak_b AS (
            SELECT d.netuid, MIN(d.score_date) AS streak_start
            FROM daily_scores d
            LEFT JOIN last_fail_b f ON f.netuid = d.netuid
            WHERE d.passing_b
              AND d.score_date > COALESCE(f.last_fail_date, '2000-01-01'::date)
            GROUP BY d.netuid
        )
        SELECT
            s.netuid,
            sub.name,
            s.parabolic_score,
            s.flow_score,
            s.liquidity_score,
            s.quality_score,
            s.rank,
            s.scored_at,
            s.emission_yield_7d,
            s.emission_yield_30d,
            s.yield_adjusted_score,
            s.flow_ema_30d,
            s.flow_ema_slope,
            s.vtrust_avg,
            s.smart_money_exiting,
            COALESCE(rc.sm_entering, 0) AS sm_entering,
            COALESCE(rc.sm_exiting,  0) AS sm_exiting,
            CASE WHEN es.streak_start IS NOT NULL
                 THEN (CURRENT_DATE - es.streak_start)::int
                 ELSE NULL
            END AS entry_signal_days,
            CASE WHEN esb.streak_start IS NOT NULL
                 THEN (CURRENT_DATE - esb.streak_start)::int
                 ELSE NULL
            END AS entry_signal_days_b,
            p.tao_reserve,
            p.alpha_price_tao,
            COALESCE(
                CASE WHEN p7.price_7d_ago > 0
                     THEN (p.alpha_price_tao - p7.price_7d_ago) / p7.price_7d_ago * 100
                END,
                p.ts_price_change_7d
            ) as price_change_7d,
            COALESCE(
                CASE WHEN p30.price_30d_ago > 0
                     THEN (p.alpha_price_tao - p30.price_30d_ago) / p30.price_30d_ago * 100
                END,
                p.ts_price_change_30d
            ) as price_change_30d
        FROM latest_scores s
        JOIN subnets sub ON sub.netuid = s.netuid
        LEFT JOIN latest_pool p ON p.netuid = s.netuid
        LEFT JOIN pool_7d p7 ON p7.netuid = s.netuid
        LEFT JOIN pool_30d p30 ON p30.netuid = s.netuid
        LEFT JOIN rotation_counts rc ON rc.netuid = s.netuid
        LEFT JOIN entry_streak   es  ON es.netuid  = s.netuid
        LEFT JOIN entry_streak_b esb ON esb.netuid = s.netuid
        ORDER BY s.parabolic_score DESC
        LIMIT :limit OFFSET :offset
    """)

    count_sql = text("""
        SELECT COUNT(DISTINCT netuid) FROM subnet_scores WHERE netuid != 0
    """)

    with get_session() as session:
        rows = session.execute(sql, {
            "blocks_7d":  _BLOCKS_PER_DAY * 7,
            "blocks_30d": _BLOCKS_PER_DAY * 30,
            "limit":      limit,
            "offset":     offset,
        }).mappings().all()
        total = session.execute(count_sql).scalar() or 0
        consensus_map = get_all_consensus_signals(session)

    def _make_consensus(netuid: int) -> ConsensusInfo | None:
        c = consensus_map.get(netuid)
        if not c:
            return None
        return ConsensusInfo(
            validator_count=c["validator_count"],
            signal_strength=c["signal_strength"],
            aggregate_conviction=0.0,
            validators=[],
            detected_at=c["detected_at"],
        )

    subnets = [
        SubnetSummary(
            netuid=r["netuid"],
            name=r["name"],
            parabolic_score=float(r["parabolic_score"] or 0),
            flow_score=float(r["flow_score"] or 0),
            liquidity_score=float(r["liquidity_score"] or 0),
            quality_score=float(r["quality_score"] or 0),
            rank=r["rank"],
            tao_reserve=float(r["tao_reserve"]) if r["tao_reserve"] else None,
            alpha_price_tao=float(r["alpha_price_tao"]) if r["alpha_price_tao"] else None,
            price_change_7d=float(r["price_change_7d"]) if r["price_change_7d"] else None,
            price_change_30d=float(r["price_change_30d"]) if r["price_change_30d"] else None,
            scored_at=r["scored_at"],
            consensus=_make_consensus(r["netuid"]),
            emission_yield_7d=float(r["emission_yield_7d"]) if r["emission_yield_7d"] else None,
            emission_yield_30d=float(r["emission_yield_30d"]) if r["emission_yield_30d"] else None,
            yield_adjusted_score=float(r["yield_adjusted_score"]) if r["yield_adjusted_score"] else None,
            flow_ema_30d=float(r["flow_ema_30d"]) if r["flow_ema_30d"] is not None else None,
            flow_ema_slope=float(r["flow_ema_slope"]) if r["flow_ema_slope"] is not None else None,
            vtrust_avg=float(r["vtrust_avg"]) if r["vtrust_avg"] is not None else None,
            smart_money_exiting=int(r["smart_money_exiting"]) if r["smart_money_exiting"] is not None else None,
            sm_entering=int(r["sm_entering"]),
            sm_exiting=int(r["sm_exiting"]),
            entry_signal_days=int(r["entry_signal_days"]) if r["entry_signal_days"] is not None else None,
            entry_signal_days_b=int(r["entry_signal_days_b"]) if r["entry_signal_days_b"] is not None else None,
        )
        for r in rows
    ]

    return LeaderboardResponse(subnets=subnets, total=int(total))


# ── Subnet detail ─────────────────────────────────────────────────────────────

@router.get("/{netuid}", response_model=SubnetDetail)
def subnet_detail(netuid: int):
    """Latest score + pool state + deregistration risk + meta for one subnet."""
    subnet_sql = text("""
        SELECT netuid, name, owner_hotkey,
               registration_timestamp, active_validators, active_miners, active_keys,
               tempo, immunity_period, registration_cost_tao,
               description, category, github_url, website_url, discord_url, twitter_url
        FROM subnets WHERE netuid = :n
    """)
    score_sql  = text("""
        SELECT netuid, parabolic_score, flow_score, liquidity_score, quality_score, rank, scored_at,
               emission_yield_30d, flow_ema_30d, flow_ema_slope,
               vtrust_avg, vtrust_median, metagraph_validators, metagraph_miners
        FROM subnet_scores WHERE netuid = :n ORDER BY scored_at DESC LIMIT 1
    """)
    pool_sql   = text("""
        SELECT block_number, tao_reserve, alpha_reserve, alpha_price_tao, slippage_1k_tao
        FROM subnet_pool_snapshots WHERE netuid = :n ORDER BY block_number DESC LIMIT 1
    """)
    dereg_sql  = text("""
        SELECT deregistration_rank, total_subnets
        FROM deregistration_snapshots WHERE netuid = :n ORDER BY fetched_at DESC LIMIT 1
    """)

    with get_session() as session:
        subnet = session.execute(subnet_sql, {"n": netuid}).mappings().first()
        if not subnet:
            raise HTTPException(status_code=404, detail=f"Subnet {netuid} not found")
        score_row = session.execute(score_sql, {"n": netuid}).mappings().first()
        pool_row  = session.execute(pool_sql,  {"n": netuid}).mappings().first()
        dereg_row = session.execute(dereg_sql, {"n": netuid}).mappings().first()

    latest_score = SubnetScore(
        netuid=score_row["netuid"],
        name=subnet["name"],
        parabolic_score=float(score_row["parabolic_score"] or 0),
        flow_score=float(score_row["flow_score"] or 0),
        liquidity_score=float(score_row["liquidity_score"] or 0),
        quality_score=float(score_row["quality_score"] or 0),
        rank=score_row["rank"],
        scored_at=score_row["scored_at"],
        emission_yield_30d=float(score_row["emission_yield_30d"]) if score_row["emission_yield_30d"] else None,
        flow_ema_30d=float(score_row["flow_ema_30d"]) if score_row["flow_ema_30d"] is not None else None,
        flow_ema_slope=float(score_row["flow_ema_slope"]) if score_row["flow_ema_slope"] is not None else None,
        vtrust_avg=float(score_row["vtrust_avg"]) if score_row["vtrust_avg"] is not None else None,
        vtrust_median=float(score_row["vtrust_median"]) if score_row["vtrust_median"] is not None else None,
        metagraph_validators=score_row["metagraph_validators"],
        metagraph_miners=score_row["metagraph_miners"],
    ) if score_row else None

    latest_pool = PoolState(
        block_number=pool_row["block_number"],
        tao_reserve=float(pool_row["tao_reserve"]) if pool_row["tao_reserve"] else None,
        alpha_reserve=float(pool_row["alpha_reserve"]) if pool_row["alpha_reserve"] else None,
        alpha_price_tao=float(pool_row["alpha_price_tao"]) if pool_row["alpha_price_tao"] else None,
        slippage_1k_tao=float(pool_row["slippage_1k_tao"]) if pool_row["slippage_1k_tao"] else None,
    ) if pool_row else None

    dereg = None
    if dereg_row and dereg_row["deregistration_rank"] is not None:
        rank = int(dereg_row["deregistration_rank"])
        total = int(dereg_row["total_subnets"] or 128)
        dereg = DeregistrationInfo(
            rank=rank,
            total_subnets=total,
            safety_pct=round(rank / total * 100, 1),
        )

    meta = SubnetMeta(
        registration_timestamp=subnet["registration_timestamp"],
        active_validators=subnet["active_validators"],
        active_miners=subnet["active_miners"],
        active_keys=subnet["active_keys"],
        tempo=subnet["tempo"],
        immunity_period=subnet["immunity_period"],
        registration_cost_tao=float(subnet["registration_cost_tao"]) if subnet["registration_cost_tao"] else None,
        description=subnet["description"],
        category=subnet["category"],
        github_url=subnet["github_url"],
        website_url=subnet["website_url"],
        discord_url=subnet["discord_url"],
        twitter_url=subnet["twitter_url"],
    )

    return SubnetDetail(
        netuid=subnet["netuid"],
        name=subnet["name"],
        owner_hotkey=subnet["owner_hotkey"],
        latest_score=latest_score,
        latest_pool=latest_pool,
        deregistration=dereg,
        meta=meta,
    )


# ── Consensus signal ─────────────────────────────────────────────────────────

@router.get("/{netuid}/consensus", response_model=ConsensusInfo | None)
def subnet_consensus(netuid: int):
    """Latest validator consensus signal for one subnet, or null if none."""
    with get_session() as session:
        data = get_consensus_for_subnet(session, netuid)
    if not data:
        return None
    return ConsensusInfo(
        validator_count=data["validator_count"],
        signal_strength=data["signal_strength"],
        aggregate_conviction=data["aggregate_conviction"],
        validators=[
            ValidatorInfo(
                hotkey=v["hotkey"],
                name=v.get("name"),
                alpha_rank=v.get("alpha_rank"),
                dominance=v.get("dominance"),
            )
            for v in data.get("validators", [])
        ],
        detected_at=data.get("detected_at"),
    )


# ── Subnet yield + validator selector ────────────────────────────────────────

@router.get("/{netuid}/yield", response_model=SubnetYield)
def subnet_yield(netuid: int):
    """
    Subnet staking yield and ranked validator list for the yield selector.

    Returns subnet APY (7d and 30d trailing) plus all validators currently
    staked in this subnet, ranked by estimated delegator APY.

    Delegator APY = subnet_apy_30d × (1 - validator_take)
    (Phase 5 will upgrade this to: subnet_apy × (1 - take) × vtrust_percentile)
    """
    subnet_sql = text("SELECT netuid, name FROM subnets WHERE netuid = :n")
    score_sql  = text("""
        SELECT emission_yield_7d, emission_yield_30d, yield_adjusted_score
        FROM subnet_scores
        WHERE netuid = :n
        ORDER BY scored_at DESC
        LIMIT 1
    """)
    validators_sql = text("""
        WITH current_stakes AS (
            SELECT DISTINCT ON (vss.validator_hotkey)
                vss.validator_hotkey,
                vss.stake_tao
            FROM validator_stake_snapshots vss
            WHERE vss.netuid = :n
            ORDER BY vss.validator_hotkey, vss.block_number DESC
        ),
        latest_scores AS (
            SELECT DISTINCT ON (vs.validator_hotkey)
                vs.validator_hotkey,
                vs.composite_score,
                vs.tier
            FROM validator_scores vs
            WHERE vs.netuid = 0
            ORDER BY vs.validator_hotkey, vs.scored_at DESC
        ),
        latest_vtrust AS (
            SELECT DISTINCT ON (ms.hotkey)
                ms.hotkey,
                ms.vtrust
            FROM metagraph_snapshots ms
            WHERE ms.netuid = :n AND ms.validator_permit = TRUE
            ORDER BY ms.hotkey, ms.block_number DESC
        )
        SELECT
            cs.validator_hotkey,
            v.name,
            v.alpha_rank,
            v.take,
            cs.stake_tao,
            ls.composite_score,
            ls.tier,
            lv.vtrust
        FROM current_stakes cs
        JOIN validators v ON v.hotkey = cs.validator_hotkey
        LEFT JOIN latest_scores ls ON ls.validator_hotkey = cs.validator_hotkey
        LEFT JOIN latest_vtrust lv ON lv.hotkey = cs.validator_hotkey
        ORDER BY cs.stake_tao DESC NULLS LAST
    """)

    with get_session() as session:
        subnet = session.execute(subnet_sql, {"n": netuid}).mappings().first()
        if not subnet:
            raise HTTPException(status_code=404, detail=f"Subnet {netuid} not found")
        score_row = session.execute(score_sql, {"n": netuid}).mappings().first()
        val_rows  = session.execute(validators_sql, {"n": netuid}).mappings().all()

    apy_30d = float(score_row["emission_yield_30d"]) if score_row and score_row["emission_yield_30d"] else None

    validators = []
    for r in val_rows:
        take = float(r["take"]) if r["take"] is not None else None
        vtrust = float(r["vtrust"]) if r["vtrust"] is not None else None
        delegator_apy = (apy_30d * (1.0 - take)) if (apy_30d is not None and take is not None) else None
        vtrust_corrected_apy = (
            round(delegator_apy * vtrust, 2)
            if delegator_apy is not None and vtrust is not None
            else None
        )
        validators.append(SubnetValidatorYield(
            hotkey=r["validator_hotkey"],
            name=r["name"],
            alpha_rank=r["alpha_rank"],
            composite_score=float(r["composite_score"]) if r["composite_score"] else None,
            tier=r["tier"],
            take=take,
            stake_tao=float(r["stake_tao"]) if r["stake_tao"] else None,
            delegator_apy=round(delegator_apy, 2) if delegator_apy is not None else None,
            vtrust=vtrust,
            vtrust_corrected_apy=vtrust_corrected_apy,
        ))

    # Sort by vtrust-corrected APY when available, else delegator_apy
    validators.sort(
        key=lambda v: v.vtrust_corrected_apy if v.vtrust_corrected_apy is not None else (v.delegator_apy or -1),
        reverse=True,
    )

    return SubnetYield(
        netuid=netuid,
        name=subnet["name"],
        subnet_apy_7d=float(score_row["emission_yield_7d"]) if score_row and score_row["emission_yield_7d"] else None,
        subnet_apy_30d=apy_30d,
        yield_adjusted_score=float(score_row["yield_adjusted_score"]) if score_row and score_row["yield_adjusted_score"] else None,
        validators=validators,
    )


# ── Flow EMA history ─────────────────────────────────────────────────────────

@router.get("/{netuid}/flow", response_model=list[FlowPoint])
def subnet_flow_history(
    netuid: int,
    days: int = Query(default=90, le=415),
):
    """
    Daily net TAO inflow and 30-day half-life EMA for one subnet.

    Returns one point per calendar day for the last `days` days.
    daily_flow = tao_reserve[day] - tao_reserve[day-1]  (positive = inflow)
    flow_ema   = 30-day half-life EMA of daily_flow (α ≈ 0.0229/day)
    """
    import math
    from collections import defaultdict

    ALPHA = 1.0 - math.exp(-math.log(2) / 30.0)
    # Extra warm-up: 2× the requested window (cap at 90 days) so EMA is stable
    warmup_days = min(days * 2, 90)
    total_days = days + warmup_days

    sql = text("""
        SELECT DISTINCT ON (day)
            ('2025-02-14'::date + ((block_number - 4920000) / 7200)::int) AS day,
            block_number,
            tao_reserve
        FROM subnet_pool_snapshots
        WHERE netuid = :n
          AND tao_reserve IS NOT NULL AND tao_reserve > 1
          AND block_number >= (SELECT MAX(block_number) FROM subnet_pool_snapshots) - :lookback
        ORDER BY day, block_number DESC
    """)

    with get_session() as session:
        rows = session.execute(sql, {
            "n": netuid,
            "lookback": total_days * _BLOCKS_PER_DAY,
        }).fetchall()

    if len(rows) < 2:
        return []

    # Sort ascending by date
    rows = sorted(rows, key=lambda r: str(r.day))

    # Build (date, block, delta, ema) series
    points: list[tuple[str, int, float | None, float | None]] = []
    ema: float | None = None

    for i, row in enumerate(rows):
        date = str(row.day)
        block = row.block_number
        reserve = float(row.tao_reserve)

        if i == 0:
            points.append((date, block, None, None))
            prev_reserve = reserve
            continue

        daily_flow = reserve - prev_reserve
        prev_reserve = reserve

        if ema is None:
            ema = daily_flow
        else:
            ema = ALPHA * daily_flow + (1.0 - ALPHA) * ema

        points.append((date, block, daily_flow, ema))

    # Trim to the requested `days` window (drop warm-up period)
    result_points = points[-days:] if len(points) > days else points

    return [
        FlowPoint(
            date=p[0],
            block_number=p[1],
            daily_flow=round(p[2], 4) if p[2] is not None else None,
            flow_ema=round(p[3], 4) if p[3] is not None else None,
        )
        for p in result_points
    ]


# ── Rotation signals ─────────────────────────────────────────────────────────

@router.get("/{netuid}/rotations", response_model=RotationSummary)
def subnet_rotations(
    netuid: int,
    epochs: int = Query(default=5, le=20),
):
    """
    Validator rotation signals for one subnet.

    Returns which validators are entering or exiting this subnet based on
    stake changes across the last `epochs` epoch windows (~72 min each).
    smart_money_exiting ≥ 2 is a Tier 1 exit signal.
    """
    subnet_sql = text("SELECT netuid, name FROM subnets WHERE netuid = :n")
    rotation_sql = text("""
        WITH recent_epochs AS (
            SELECT DISTINCT epoch_block
            FROM validator_rotation_signals
            ORDER BY epoch_block DESC
            LIMIT :epochs
        )
        SELECT
            r.validator_hotkey,
            v.name,
            r.alpha_rank,
            r.direction,
            r.stake_tao,
            r.prev_stake_tao,
            r.delta_tao,
            r.delta_pct,
            r.epoch_block,
            r.detected_at
        FROM validator_rotation_signals r
        JOIN validators v ON v.hotkey = r.validator_hotkey
        JOIN recent_epochs re ON re.epoch_block = r.epoch_block
        WHERE r.netuid = :n
        ORDER BY r.epoch_block DESC, ABS(r.delta_tao) DESC NULLS LAST
    """)
    smart_sql = text("""
        SELECT COALESCE(smart_money_exiting, 0) AS smart_money_exiting
        FROM subnet_scores
        WHERE netuid = :n
        ORDER BY scored_at DESC
        LIMIT 1
    """)

    with get_session() as session:
        subnet = session.execute(subnet_sql, {"n": netuid}).mappings().first()
        if not subnet:
            raise HTTPException(status_code=404, detail=f"Subnet {netuid} not found")
        rot_rows = session.execute(rotation_sql, {"n": netuid, "epochs": epochs}).mappings().all()
        smart_row = session.execute(smart_sql, {"n": netuid}).mappings().first()

    smart_money_exiting = int(smart_row["smart_money_exiting"]) if smart_row else 0

    def _make_event(r) -> RotationEvent:
        return RotationEvent(
            validator_hotkey=r["validator_hotkey"],
            name=r["name"],
            alpha_rank=r["alpha_rank"],
            direction=r["direction"],
            stake_tao=float(r["stake_tao"]) if r["stake_tao"] is not None else None,
            prev_stake_tao=float(r["prev_stake_tao"]) if r["prev_stake_tao"] is not None else None,
            delta_tao=float(r["delta_tao"]) if r["delta_tao"] is not None else None,
            delta_pct=float(r["delta_pct"]) if r["delta_pct"] is not None else None,
            epoch_block=r["epoch_block"],
            detected_at=str(r["detected_at"]),
        )

    entering = [_make_event(r) for r in rot_rows if r["direction"] == "entering"]
    exiting  = [_make_event(r) for r in rot_rows if r["direction"] == "exiting"]

    return RotationSummary(
        netuid=netuid,
        name=subnet["name"],
        entering=entering,
        exiting=exiting,
        smart_money_exiting=smart_money_exiting,
        exit_signal=smart_money_exiting >= 2,
    )


# ── Score history ─────────────────────────────────────────────────────────────

@router.get("/{netuid}/scores", response_model=list[ScorePoint])
def subnet_score_history(
    netuid: int,
    days: int = Query(default=365, le=600),
):
    """
    Score history for one subnet, one point per day (last score of each day).
    Covers the last `days` days.
    """
    from_block = max(4_920_000, 4_920_000 + (415 - days) * 7_200)
    sql = text("""
        SELECT DISTINCT ON (block_day)
            ('2025-02-14'::date + ((block_number - 4920000) / 7200)::int) AS block_day,
            block_number,
            parabolic_score,
            flow_score,
            liquidity_score,
            quality_score
        FROM subnet_scores
        WHERE netuid = :n
          AND block_number >= :from_block
        ORDER BY block_day, block_number DESC
    """)
    with get_session() as session:
        rows = session.execute(sql, {"n": netuid, "from_block": from_block}).mappings().all()

    return [
        ScorePoint(
            block_number=r["block_number"],
            date=str(r["block_day"]),
            parabolic_score=float(r["parabolic_score"] or 0),
            flow_score=float(r["flow_score"] or 0),
            liquidity_score=float(r["liquidity_score"] or 0),
            quality_score=float(r["quality_score"] or 0),
        )
        for r in rows
    ]


# ── Price / pool history ──────────────────────────────────────────────────────

@router.get("/{netuid}/pool", response_model=list[PricePoint])
def subnet_pool_history(
    netuid: int,
    days: int = Query(default=365, le=600),
):
    """
    Daily-sampled pool + price history for one subnet.

    Returns one data point per calendar day (the last snapshot in each day),
    covering the last `days` days. This avoids the live-pipeline data flooding
    out historical data when the endpoint is called with a small limit.
    """
    # Derive date from block_number (fetched_at reflects when backfill ran, not data date)
    sql = text("""
        SELECT DISTINCT ON (block_day)
            ('2025-02-14'::date + ((block_number - 4920000) / 7200)::int) AS block_day,
            block_number,
            tao_reserve,
            alpha_price_tao
        FROM subnet_pool_snapshots
        WHERE netuid = :n
          AND alpha_price_tao IS NOT NULL
          AND alpha_price_tao > 0
          AND block_number >= :from_block
        ORDER BY block_day, block_number DESC
    """)
    from_block = max(4_920_000, 4_920_000 + (415 - days) * 7_200)
    with get_session() as session:
        rows = session.execute(sql, {"n": netuid, "from_block": from_block}).mappings().all()

    return [
        PricePoint(
            block_number=r["block_number"],
            date=str(r["block_day"]),
            tao_reserve=float(r["tao_reserve"]) if r["tao_reserve"] else None,
            alpha_price_tao=float(r["alpha_price_tao"]) if r["alpha_price_tao"] else None,
        )
        for r in rows
    ]


# ── Subnet notes (CRUD) ───────────────────────────────────────────────────────

@router.get("/{netuid}/notes", response_model=list[SubnetNote])
def list_notes(netuid: int):
    """All notes for one subnet, newest first."""
    sql = text("""
        SELECT id, netuid, content, created_at, updated_at
        FROM subnet_notes
        WHERE netuid = :n
        ORDER BY created_at DESC
    """)
    with get_session() as session:
        rows = session.execute(sql, {"n": netuid}).mappings().all()
    return [SubnetNote(**dict(r)) for r in rows]


@router.post("/{netuid}/notes", response_model=SubnetNote, status_code=201)
def create_note(netuid: int, body: SubnetNoteCreate):
    """Create a new note for a subnet."""
    sql = text("""
        INSERT INTO subnet_notes (netuid, content)
        VALUES (:n, :content)
        RETURNING id, netuid, content, created_at, updated_at
    """)
    with get_session() as session:
        row = session.execute(sql, {"n": netuid, "content": body.content.strip()}).mappings().first()
        if not row:
            raise HTTPException(status_code=500, detail="Insert failed")
        return SubnetNote(**dict(row))


@router.put("/{netuid}/notes/{note_id}", response_model=SubnetNote)
def update_note(netuid: int, note_id: int, body: SubnetNoteUpdate):
    """Update the content of an existing note."""
    sql = text("""
        UPDATE subnet_notes
        SET content = :content, updated_at = NOW()
        WHERE id = :note_id AND netuid = :n
        RETURNING id, netuid, content, created_at, updated_at
    """)
    with get_session() as session:
        row = session.execute(sql, {
            "n": netuid, "note_id": note_id, "content": body.content.strip()
        }).mappings().first()
    if not row:
        raise HTTPException(status_code=404, detail="Note not found")
    return SubnetNote(**dict(row))


@router.delete("/{netuid}/notes/{note_id}", status_code=204)
def delete_note(netuid: int, note_id: int):
    """Delete a note."""
    sql = text("DELETE FROM subnet_notes WHERE id = :note_id AND netuid = :n")
    with get_session() as session:
        result = session.execute(sql, {"n": netuid, "note_id": note_id})
    if result.rowcount == 0:
        raise HTTPException(status_code=404, detail="Note not found")


# ── Charts ─────────────────────────────────────────────────────────────────────

@router.get("/{netuid}/chart", response_model=ChartResponse)
def subnet_chart(
    netuid: int,
    days: int = Query(default=415, le=600),
    strategy: str | None = Query(default=None, description="Filter by strategy: A, N2, or null for both"),
):
    """
    Price history + backtest trade overlays for one subnet.
    Trail-25 stop series is computed server-side for each trade.
    """
    from_block = max(4_920_000, 4_920_000 + (415 - days) * _BLOCKS_PER_DAY)

    price_sql = text("""
        SELECT DISTINCT ON (block_day)
            ('2025-02-14'::date + ((block_number - 4920000) / 7200)::int) AS block_day,
            block_number,
            alpha_price_tao
        FROM subnet_pool_snapshots
        WHERE netuid = :n
          AND alpha_price_tao IS NOT NULL
          AND alpha_price_tao > 0
          AND block_number >= :from_block
        ORDER BY block_day, block_number DESC
    """)

    trades_sql = text("""
        SELECT id, strategy, entry_date, exit_date,
               entry_price, exit_price, size_tao, pnl, return_pct, status,
               realized_tao, remaining_alpha_qty, partial_take_profit,
               partial_take_profit_date, partial_take_profit_price
        FROM backtest_trades
        WHERE netuid = :n
          AND (:strat IS NULL OR strategy = :strat)
        ORDER BY entry_date
    """)

    score_sql = text("""
        SELECT block_number, netuid, parabolic_score
        FROM subnet_scores
        WHERE netuid = :n
        ORDER BY block_number
    """)

    name_sql = text("SELECT name FROM subnets WHERE netuid = :n")

    with get_session() as session:
        price_rows = session.execute(price_sql, {"n": netuid, "from_block": from_block}).mappings().all()
        trade_rows = session.execute(trades_sql, {"n": netuid, "strat": strategy}).mappings().all()
        score_rows = session.execute(score_sql, {"n": netuid}).mappings().all()
        name_row   = session.execute(name_sql, {"n": netuid}).mappings().first()

    subnet_name = name_row["name"] if name_row else None
    score_lookup = _build_score_lookup(score_rows)

    price_series = [
        PricePoint(
            block_number=r["block_number"],
            date=str(r["block_day"]),
            tao_reserve=None,
            alpha_price_tao=float(r["alpha_price_tao"]),
        )
        for r in price_rows
    ]

    trades_out: list[BacktestTradeOut] = []
    for t in trade_rows:
        entry_d = str(t["entry_date"])
        exit_d  = str(t["exit_date"]) if t["exit_date"] else None

        # A and C1 use static Trail-25. N2 uses approved V4 display logic:
        # every 7th in-trade day, if parabolic score < 45, tighten to 15%.
        trail: list[TrailPoint] = []
        peak = float(t["entry_price"])
        trail_pct = 0.25
        in_trade_idx = 0
        for p in price_series:
            if p.date < entry_d:
                continue
            if exit_d and p.date > exit_d:
                break
            price = p.alpha_price_tao or peak
            if t["strategy"] == "N2" and in_trade_idx > 0 and in_trade_idx % 7 == 0:
                score = _score_at_date(score_lookup, p.date, netuid)
                if score is not None and score < 45:
                    trail_pct = 0.15
            if price > peak:
                peak = price
            trail.append(TrailPoint(date=p.date, stop=round(peak * (1 - trail_pct), 10)))
            in_trade_idx += 1

        trades_out.append(BacktestTradeOut(
            id=t["id"],
            strategy=t["strategy"],
            entry_date=entry_d,
            exit_date=exit_d,
            entry_price=float(t["entry_price"]),
            exit_price=float(t["exit_price"]) if t["exit_price"] is not None else None,
            size_tao=float(t["size_tao"]),
            pnl=float(t["pnl"]) if t["pnl"] is not None else None,
            return_pct=float(t["return_pct"]) if t["return_pct"] is not None else None,
            status=t["status"],
            realized_tao=float(t["realized_tao"]) if t["realized_tao"] is not None else None,
            remaining_alpha_qty=float(t["remaining_alpha_qty"]) if t["remaining_alpha_qty"] is not None else None,
            partial_take_profit=bool(t["partial_take_profit"]) if t["partial_take_profit"] is not None else None,
            partial_take_profit_date=str(t["partial_take_profit_date"]) if t["partial_take_profit_date"] else None,
            partial_take_profit_price=float(t["partial_take_profit_price"]) if t["partial_take_profit_price"] is not None else None,
            trail_series=trail,
        ))

    # C1 floor series: rolling 30-day minimum price, smoothed with 7-day EMA.
    # Tracks where price actually found support — not where it fell from.
    # Much more accurate than ATH-based floor for established subnets that crashed.
    FLOOR_WINDOW = 30
    EMA_SPAN     = 7
    prices_list  = [(p.date, p.alpha_price_tao) for p in price_series if p.alpha_price_tao]
    c1_floor: list[FloorPoint] = []

    # Step 1: rolling 30-day minimum
    raw_floors: list[tuple[str, float]] = []
    for i, (date, _price) in enumerate(prices_list):
        start  = max(0, i - FLOOR_WINDOW + 1)
        window = [v for _, v in prices_list[start: i + 1]]
        if len(window) < 7:
            continue
        raw_floors.append((date, min(window)))

    # Step 2: 7-day EMA over the raw floor values
    if raw_floors:
        alpha = 2.0 / (EMA_SPAN + 1)
        ema   = raw_floors[0][1]
        for date, val in raw_floors:
            ema = val * alpha + ema * (1 - alpha)
            c1_floor.append(FloorPoint(date=date, floor=round(ema, 10)))

    return ChartResponse(
        netuid=netuid,
        name=subnet_name,
        price_series=price_series,
        trades=trades_out,
        c1_floor_series=c1_floor,
    )
