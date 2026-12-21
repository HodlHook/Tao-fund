"""C1 de-risk transforms.

C1 is a valid tail-capture sleeve, but the current stack is dominated by one
open moonshot. This lab tests transformations that make the result less
dependent on unlimited upside.

Usage:
  DATABASE_URL=... python -m src.backtest.c1_derisk_lab
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass

from sqlalchemy import text

from src.backtest.robustness import ApprovalGate, Trade, apply_partial_take_profit, calculate_robustness
from src.db.connection import get_session

OUTPUT_PATH = "data/backtest/c1_derisk_lab.csv"


@dataclass(frozen=True)
class DeriskSpec:
    label: str
    size_tao: float = 0.5
    cap_return: float | None = None
    take_profit_return: float | None = None
    take_fraction: float = 0.0
    closed_only: bool = False


def load_c1_trades() -> list[Trade]:
    sql = text("""
        SELECT strategy, netuid, entry_date, size_tao, COALESCE(pnl, 0) AS pnl_tao, status
        FROM backtest_trades
        WHERE strategy = 'C1'
        ORDER BY entry_date, netuid
    """)
    with get_session() as session:
        rows = session.execute(sql).mappings().all()
    return [
        Trade(
            strategy=r["strategy"],
            netuid=int(r["netuid"]),
            entry_date=r["entry_date"],
            size_tao=float(r["size_tao"] or 0),
            pnl_tao=float(r["pnl_tao"] or 0),
            status=r["status"],
        )
        for r in rows
    ]


def transform_c1(trades: list[Trade], spec: DeriskSpec) -> list[Trade]:
    out: list[Trade] = []
    for trade in trades:
        if spec.closed_only and trade.status.lower() != "closed":
            continue
        realized_return = trade.pnl_tao / trade.size_tao if trade.size_tao else 0.0
        adjusted_return = realized_return
        if spec.take_profit_return is not None and realized_return > spec.take_profit_return:
            adjusted = apply_partial_take_profit(
                Trade(
                    strategy=trade.strategy,
                    netuid=trade.netuid,
                    entry_date=trade.entry_date,
                    size_tao=spec.size_tao,
                    pnl_tao=realized_return * spec.size_tao,
                    status=trade.status,
                ),
                take_profit_return=spec.take_profit_return,
                take_fraction=spec.take_fraction,
            )
            adjusted_return = adjusted.pnl_tao / adjusted.size_tao if adjusted.size_tao else 0.0
        if spec.cap_return is not None:
            adjusted_return = min(adjusted_return, spec.cap_return)
        out.append(Trade(
            strategy=trade.strategy,
            netuid=trade.netuid,
            entry_date=trade.entry_date,
            size_tao=spec.size_tao,
            pnl_tao=adjusted_return * spec.size_tao,
            status=trade.status,
        ))
    return out


def specs() -> list[DeriskSpec]:
    return [
        DeriskSpec("base 0.5"),
        DeriskSpec("size 0.25", size_tao=0.25),
        DeriskSpec("closed only", closed_only=True),
        DeriskSpec("cap 10x", cap_return=10),
        DeriskSpec("cap 25x", cap_return=25),
        DeriskSpec("cap 50x", cap_return=50),
        DeriskSpec("size 0.25 + cap 25x", size_tao=0.25, cap_return=25),
        DeriskSpec("take 50% at 10x", take_profit_return=10, take_fraction=0.5),
        DeriskSpec("take 50% at 25x", take_profit_return=25, take_fraction=0.5),
        DeriskSpec("take 75% at 10x", take_profit_return=10, take_fraction=0.75),
        DeriskSpec("size 0.25 + take 50% at 10x", size_tao=0.25, take_profit_return=10, take_fraction=0.5),
    ]


def run(limit: int = 20) -> list[dict]:
    trades = load_c1_trades()
    gate = ApprovalGate(min_trades=30, min_profit_factor=1.5, allow_negative_median=False)
    rows: list[dict] = []
    for spec in specs():
        adjusted = transform_c1(trades, spec)
        m = calculate_robustness("C1", adjusted, gate)
        rows.append({
            "label": spec.label,
            "trades": m.trades,
            "pnl": m.total_pnl_tao,
            "closed": m.closed_pnl_tao,
            "open": m.open_pnl_tao,
            "median": m.median_return_pct,
            "pf": m.profit_factor,
            "top1": m.top1_share_pct,
            "ex_top1": m.pnl_ex_top1_tao,
            "ex_top5": m.pnl_ex_top5_tao,
            "approved": m.approved_core,
            "failures": ",".join(m.gate_failures),
        })

    rows.sort(key=lambda r: (1 if r["approved"] else 0, r["ex_top1"], r["pnl"]), reverse=True)
    print("\nC1 DERISK LAB")
    print("label trades pnl closed open median% pf top1% ex_top1 ex_top5 gate")
    for row in rows[:limit]:
        print(
            f"{row['label']:<30} {row['trades']:>5} "
            f"{row['pnl']:>+8.2f} {row['closed']:>+8.2f} {row['open']:>+8.2f} "
            f"{(row['median'] or 0):>7.1f} {(row['pf'] or 0):>5.2f} "
            f"{(row['top1'] or 0):>6.1f} {row['ex_top1']:>+8.2f} {row['ex_top5']:>+8.2f} "
            f"{'PASS' if row['approved'] else row['failures']}"
        )
    import pandas as pd
    pd.DataFrame(rows).to_csv(OUTPUT_PATH, index=False)
    print(f"\nSaved full results to {OUTPUT_PATH}")
    return rows


def main() -> None:
    parser = argparse.ArgumentParser(description="C1 de-risk transform lab")
    parser.add_argument("--limit", type=int, default=20)
    args = parser.parse_args()
    run(limit=args.limit)


if __name__ == "__main__":
    main()
