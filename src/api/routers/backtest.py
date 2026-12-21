from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query
from sqlalchemy import text

from src.api.schemas import (
    BacktestPortfolioResponse,
    BacktestPositionProfit,
    BacktestStrategySummary,
    BacktestSubnetPositionSummary,
)
from src.backtest.robustness import Trade, calculate_robustness
from src.backtest.scenarios import SCENARIOS, transform_trade
from src.db.connection import get_session

router = APIRouter(prefix="/backtest")


def _load_n2_v3_keys(session) -> set[tuple[str, int, object]]:
    """SQL-only version of the N2-v3 filter, safe for the lean API image."""
    sql = text("""
        SELECT bt.strategy, bt.netuid, bt.entry_date
        FROM backtest_trades bt
        JOIN LATERAL (
            SELECT ps.alpha_price_tao::float AS price_now
            FROM subnet_pool_snapshots ps
            WHERE ps.netuid = bt.netuid
              AND ps.alpha_price_tao IS NOT NULL
              AND ps.alpha_price_tao > 0
              AND ('2025-02-14'::date + ((ps.block_number - 4920000) / 7200)::int) <= bt.entry_date
            ORDER BY ('2025-02-14'::date + ((ps.block_number - 4920000) / 7200)::int) DESC, ps.block_number DESC
            LIMIT 1
        ) px_now ON TRUE
        JOIN LATERAL (
            SELECT ps.alpha_price_tao::float AS price_7
            FROM subnet_pool_snapshots ps
            WHERE ps.netuid = bt.netuid
              AND ps.alpha_price_tao IS NOT NULL
              AND ps.alpha_price_tao > 0
              AND ('2025-02-14'::date + ((ps.block_number - 4920000) / 7200)::int) <= bt.entry_date - INTERVAL '7 days'
            ORDER BY ('2025-02-14'::date + ((ps.block_number - 4920000) / 7200)::int) DESC, ps.block_number DESC
            LIMIT 1
        ) px_7 ON TRUE
        JOIN LATERAL (
            SELECT ps.alpha_price_tao::float AS price_30
            FROM subnet_pool_snapshots ps
            WHERE ps.netuid = bt.netuid
              AND ps.alpha_price_tao IS NOT NULL
              AND ps.alpha_price_tao > 0
              AND ('2025-02-14'::date + ((ps.block_number - 4920000) / 7200)::int) <= bt.entry_date - INTERVAL '30 days'
            ORDER BY ('2025-02-14'::date + ((ps.block_number - 4920000) / 7200)::int) DESC, ps.block_number DESC
            LIMIT 1
        ) px_30 ON TRUE
        JOIN LATERAL (
            SELECT ss.parabolic_score::float AS parabolic_score
            FROM subnet_scores ss
            WHERE ss.netuid = bt.netuid
              AND ('2025-02-14'::date + ((ss.block_number - 4920000) / 7200)::int) <= bt.entry_date
            ORDER BY ('2025-02-14'::date + ((ss.block_number - 4920000) / 7200)::int) DESC, ss.block_number DESC
            LIMIT 1
        ) score ON TRUE
        WHERE bt.strategy = 'N2'
          AND ((px_now.price_now - px_7.price_7) / px_7.price_7 * 100) BETWEEN 5 AND 50
          AND ((px_now.price_now - px_30.price_30) / px_30.price_30 * 100) <= 50
          AND score.parabolic_score >= 55
    """)
    rows = session.execute(sql).mappings().all()
    return {(r["strategy"], int(r["netuid"]), r["entry_date"]) for r in rows}


@router.get("/portfolio", response_model=BacktestPortfolioResponse)
def backtest_portfolio(
    strategy: str | None = Query(default=None, description="Optional strategy filter: A, N2, C, C1"),
    scenario: str = Query(default="current", description="Sizing scenario: current, risk-capped, core-only, no-c1, no-n2, equal-0.5, equal-1.0, robust-v1"),
    cap_return: float | None = Query(default=None, ge=0, description="Optional upside cap in profit multiples. Example: 50 caps each trade at +50x P&L."),
    closed_only: bool = Query(default=False, description="Exclude open positions from all tables and totals."),
):
    """
    Portfolio-level allocation and profit view from populated backtest_trades.
    total_invested_tao is gross deployed capital across all historical positions.
    """
    if scenario not in SCENARIOS:
        raise HTTPException(status_code=400, detail=f"Unknown scenario '{scenario}'")

    scenario_def = SCENARIOS[scenario]
    sizing = scenario_def.sizing
    strategy_filter = "AND bt.strategy = :strategy" if strategy else ""
    closed_filter = "AND bt.status = 'Closed'" if closed_only else ""
    params = {"strategy": strategy}

    positions_sql = text(f"""
        SELECT
            bt.id,
            bt.netuid,
            s.name,
            bt.strategy,
            bt.entry_date,
            bt.exit_date,
            bt.size_tao,
            bt.pnl,
            bt.status
        FROM backtest_trades bt
        LEFT JOIN subnets s ON s.netuid = bt.netuid
        WHERE 1=1 {strategy_filter} {closed_filter}
        ORDER BY bt.entry_date DESC, bt.netuid, bt.strategy
    """)

    with get_session() as session:
        position_rows = session.execute(positions_sql, params).mappings().all()
        if scenario_def.n2_filter == "v3":
            n2_keys = _load_n2_v3_keys(session)
            position_rows = [
                r for r in position_rows
                if r["strategy"] != "N2" or ("N2", int(r["netuid"]), r["entry_date"]) in n2_keys
            ]

    adjusted_rows: list[dict] = []
    for r in position_rows:
        raw_strategy = r["strategy"]
        if raw_strategy not in sizing:
            continue
        raw_size = float(r["size_tao"] or 0)
        raw_pnl = float(r["pnl"]) if r["pnl"] is not None else 0.0
        transformed = transform_trade(
            Trade(
                strategy=raw_strategy,
                netuid=int(r["netuid"]),
                entry_date=r["entry_date"],
                size_tao=raw_size,
                pnl_tao=raw_pnl,
                status=r["status"],
            ),
            scenario_def,
            cap_return,
        )
        adjusted_rows.append({
            "id": int(r["id"]),
            "netuid": int(r["netuid"]),
            "name": r["name"],
            "strategy": raw_strategy,
            "entry_date": r["entry_date"],
            "exit_date": r["exit_date"],
            "size_tao": transformed.size_tao,
            "pnl": transformed.pnl_tao,
            "return_pct": transformed.return_pct,
            "status": r["status"],
        })

    positions = [
        BacktestPositionProfit(
            id=int(r["id"]),
            netuid=int(r["netuid"]),
            name=r["name"],
            strategy=r["strategy"],
            entry_date=str(r["entry_date"]),
            exit_date=str(r["exit_date"]) if r["exit_date"] else None,
            size_tao=float(r["size_tao"] or 0),
            pnl_tao=float(r["pnl"]),
            return_pct=float(r["return_pct"]) if r["return_pct"] is not None else None,
            status=r["status"],
        )
        for r in adjusted_rows
    ]

    strategy_groups: dict[str, list[Trade]] = {}
    subnet_groups: dict[tuple[int, str | None], list[dict]] = {}
    for r in adjusted_rows:
        strategy_groups.setdefault(r["strategy"], []).append(Trade(
            strategy=r["strategy"],
            netuid=int(r["netuid"]),
            entry_date=r["entry_date"],
            size_tao=float(r["size_tao"] or 0),
            pnl_tao=float(r["pnl"]),
            status=r["status"],
        ))
        subnet_groups.setdefault((int(r["netuid"]), r["name"]), []).append(r)

    strategy_summaries = []
    for strategy in sorted(strategy_groups):
        m = calculate_robustness(strategy, strategy_groups[strategy])
        strategy_summaries.append(BacktestStrategySummary(
            strategy=strategy,
            trades=m.trades,
            closed_trades=m.closed_trades,
            open_trades=m.open_trades,
            total_invested_tao=m.gross_tao,
            total_pnl_tao=m.total_pnl_tao,
            closed_pnl_tao=m.closed_pnl_tao,
            open_pnl_tao=m.open_pnl_tao,
            roi_pct=m.roi_pct,
            win_rate_pct=m.win_rate_pct,
            median_return_pct=m.median_return_pct,
            profit_factor=m.profit_factor,
            top1_share_pct=m.top1_share_pct,
            pnl_ex_top1_tao=m.pnl_ex_top1_tao,
            pnl_ex_top5_tao=m.pnl_ex_top5_tao,
            approved_core=m.approved_core,
            gate_failures=list(m.gate_failures),
        ))

    subnet_summaries: list[BacktestSubnetPositionSummary] = []
    for (netuid, name), rows in subnet_groups.items():
        invested = sum(float(r["size_tao"] or 0) for r in rows)
        pnl = sum(float(r["pnl"] or 0) for r in rows)
        closed_rows = [r for r in rows if r["status"] == "Closed"]
        win_count = sum(1 for r in closed_rows if float(r["pnl"] or 0) > 0)
        returns = [float(r["return_pct"]) for r in rows if r["return_pct"] is not None]
        subnet_summaries.append(BacktestSubnetPositionSummary(
            netuid=netuid,
            name=name,
            total_invested_tao=invested,
            open_invested_tao=sum(float(r["size_tao"] or 0) for r in rows if r["status"] != "Closed"),
            total_pnl_tao=pnl,
            roi_pct=(pnl / invested * 100) if invested else None,
            trade_count=len(rows),
            closed_count=len(closed_rows),
            win_count=win_count,
            win_rate_pct=(win_count / len(closed_rows) * 100) if closed_rows else None,
            avg_return_pct=(sum(returns) / len(returns)) if returns else None,
            strategies=sorted({r["strategy"] for r in rows}),
        ))
    subnet_summaries.sort(key=lambda row: (row.total_pnl_tao, row.total_invested_tao), reverse=True)

    total_invested = sum(s.total_invested_tao for s in subnet_summaries)
    total_pnl = sum(s.total_pnl_tao for s in subnet_summaries)

    return BacktestPortfolioResponse(
        scenario=scenario,
        cap_return=cap_return,
        total_subnets=len(subnet_summaries),
        total_positions=len(positions),
        total_invested_tao=total_invested,
        open_invested_tao=sum(s.open_invested_tao for s in subnet_summaries),
        total_pnl_tao=total_pnl,
        roi_pct=(total_pnl / total_invested * 100) if total_invested else None,
        strategy_summaries=strategy_summaries,
        subnet_summaries=subnet_summaries,
        positions=positions,
    )
