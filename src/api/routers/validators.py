from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query
from sqlalchemy import text

from src.api.schemas import ValidatorPosition, ValidatorSummary, ValidatorsResponse
from src.db.connection import get_session

router = APIRouter(prefix="/validators")


@router.get("", response_model=ValidatorsResponse)
def validator_list(
    limit: int = Query(default=50, le=200),
    tier: int | None = Query(default=None, ge=1, le=4),
):
    """
    All tracked validators ranked by composite smart-money score.
    Includes position counts and portfolio-weighted 7d return.
    Optional ?tier=1 filter for smart money only.
    """
    tier_filter = "AND vs.tier = :tier" if tier is not None else ""

    sql = text(f"""
        WITH latest_scores AS (
            SELECT DISTINCT ON (validator_hotkey)
                validator_hotkey, composite_score, tier, scored_at
            FROM validator_scores
            WHERE netuid = 0
            ORDER BY validator_hotkey, scored_at DESC
        ),
        first_entries AS (
            SELECT validator_hotkey, netuid, MIN(fetched_at) AS first_seen
            FROM validator_stake_snapshots
            WHERE netuid != 0
            GROUP BY validator_hotkey, netuid
        ),
        position_stats AS (
            SELECT
                validator_hotkey,
                COUNT(DISTINCT netuid)                                               AS position_count,
                COUNT(DISTINCT netuid) FILTER (WHERE first_seen >= NOW() - INTERVAL '7 days')  AS new_7d,
                COUNT(DISTINCT netuid) FILTER (WHERE first_seen >= NOW() - INTERVAL '24 hours') AS new_24h
            FROM first_entries
            GROUP BY validator_hotkey
        ),
        current_positions AS (
            SELECT DISTINCT ON (validator_hotkey, netuid)
                validator_hotkey, netuid, stake_tao
            FROM validator_stake_snapshots
            WHERE netuid != 0
            ORDER BY validator_hotkey, netuid, block_number DESC
        ),
        latest_pool AS (
            SELECT DISTINCT ON (netuid)
                netuid, price_change_7d
            FROM subnet_pool_snapshots
            WHERE netuid != 0
            ORDER BY netuid, block_number DESC
        ),
        portfolio_return AS (
            SELECT
                cp.validator_hotkey,
                SUM(cp.stake_tao * COALESCE(lp.price_change_7d, 0)) /
                    NULLIF(SUM(CASE WHEN lp.price_change_7d IS NOT NULL THEN cp.stake_tao ELSE 0 END), 0)
                    AS weighted_7d_return
            FROM current_positions cp
            LEFT JOIN latest_pool lp ON lp.netuid = cp.netuid
            GROUP BY cp.validator_hotkey
        )
        SELECT
            v.hotkey,
            v.name,
            v.alpha_rank,
            v.root_rank,
            v.active_subnets,
            v.dominance,
            v.global_alpha_stake_tao,
            vs.composite_score,
            vs.tier,
            vs.scored_at,
            COALESCE(ps.position_count, 0) AS position_count,
            COALESCE(ps.new_7d, 0)         AS new_positions_7d,
            COALESCE(ps.new_24h, 0)        AS new_positions_24h,
            pr.weighted_7d_return
        FROM validators v
        JOIN latest_scores vs ON vs.validator_hotkey = v.hotkey
        LEFT JOIN position_stats ps ON ps.validator_hotkey = v.hotkey
        LEFT JOIN portfolio_return pr ON pr.validator_hotkey = v.hotkey
        WHERE 1=1 {tier_filter}
        ORDER BY vs.composite_score DESC
        LIMIT :limit
    """)

    count_sql = text(f"""
        SELECT COUNT(DISTINCT vs.validator_hotkey)
        FROM validator_scores vs
        WHERE vs.netuid = 0 {tier_filter}
    """)

    params: dict = {"limit": limit}
    if tier is not None:
        params["tier"] = tier

    with get_session() as session:
        rows = session.execute(sql, params).mappings().all()
        total = session.execute(count_sql, params).scalar() or 0

    return ValidatorsResponse(
        validators=[
            ValidatorSummary(
                hotkey=r["hotkey"],
                name=r["name"],
                alpha_rank=r["alpha_rank"],
                root_rank=r["root_rank"],
                active_subnets=r["active_subnets"],
                dominance=float(r["dominance"]) if r["dominance"] else None,
                global_alpha_stake_tao=float(r["global_alpha_stake_tao"]) if r["global_alpha_stake_tao"] else None,
                composite_score=float(r["composite_score"]) if r["composite_score"] else None,
                tier=r["tier"],
                scored_at=r["scored_at"],
                position_count=int(r["position_count"]),
                new_positions_7d=int(r["new_positions_7d"]),
                new_positions_24h=int(r["new_positions_24h"]),
                weighted_7d_return=float(r["weighted_7d_return"]) if r["weighted_7d_return"] else None,
            )
            for r in rows
        ],
        total=int(total),
    )


@router.get("/{hotkey}/positions", response_model=list[ValidatorPosition])
def validator_positions(hotkey: str):
    """
    All current subnet positions for a validator, ordered by stake size.
    Includes parabolic score, price changes, and whether the position is new.
    """
    sql = text("""
        WITH current_pos AS (
            SELECT DISTINCT ON (netuid)
                netuid, stake_tao, fetched_at
            FROM validator_stake_snapshots
            WHERE validator_hotkey = :hotkey AND netuid != 0
            ORDER BY netuid, block_number DESC
        ),
        first_seen AS (
            SELECT netuid, MIN(fetched_at) AS first_seen
            FROM validator_stake_snapshots
            WHERE validator_hotkey = :hotkey AND netuid != 0
            GROUP BY netuid
        ),
        latest_scores AS (
            SELECT DISTINCT ON (netuid)
                netuid, parabolic_score
            FROM subnet_scores
            WHERE netuid != 0
            ORDER BY netuid, scored_at DESC
        ),
        latest_pool AS (
            SELECT DISTINCT ON (netuid)
                netuid, price_change_7d, price_change_30d, alpha_price_tao
            FROM subnet_pool_snapshots
            WHERE netuid != 0
            ORDER BY netuid, block_number DESC
        )
        SELECT
            cp.netuid,
            s.name,
            cp.stake_tao,
            ls.parabolic_score,
            lp.price_change_7d,
            lp.price_change_30d,
            lp.alpha_price_tao,
            fs.first_seen,
            (fs.first_seen >= NOW() - INTERVAL '7 days')  AS is_new_7d,
            (fs.first_seen >= NOW() - INTERVAL '24 hours') AS is_new_24h
        FROM current_pos cp
        LEFT JOIN subnets s       ON s.netuid  = cp.netuid
        LEFT JOIN latest_scores ls ON ls.netuid = cp.netuid
        LEFT JOIN latest_pool lp   ON lp.netuid = cp.netuid
        LEFT JOIN first_seen fs    ON fs.netuid = cp.netuid
        ORDER BY cp.stake_tao DESC NULLS LAST
    """)

    with get_session() as session:
        rows = session.execute(sql, {"hotkey": hotkey}).mappings().all()

    if not rows:
        raise HTTPException(status_code=404, detail=f"No positions found for {hotkey}")

    return [
        ValidatorPosition(
            netuid=r["netuid"],
            name=r["name"],
            stake_tao=float(r["stake_tao"]) if r["stake_tao"] else None,
            parabolic_score=float(r["parabolic_score"]) if r["parabolic_score"] else None,
            price_change_7d=float(r["price_change_7d"]) if r["price_change_7d"] else None,
            price_change_30d=float(r["price_change_30d"]) if r["price_change_30d"] else None,
            alpha_price_tao=float(r["alpha_price_tao"]) if r["alpha_price_tao"] else None,
            first_seen=r["first_seen"],
            is_new_7d=bool(r["is_new_7d"]),
            is_new_24h=bool(r["is_new_24h"]),
        )
        for r in rows
    ]
