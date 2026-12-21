"""Robustness metrics for backtest trade stacks.

The approval gate is intentionally stricter than raw P&L. A strategy that only
works because of one open moonshot should be visible as concentration risk.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from math import sqrt
from statistics import mean, median
from typing import Iterable


@dataclass(frozen=True)
class Trade:
    strategy: str
    netuid: int
    entry_date: date | None
    size_tao: float
    pnl_tao: float
    status: str = "Closed"

    @property
    def return_pct(self) -> float | None:
        if self.size_tao == 0:
            return None
        return self.pnl_tao / self.size_tao * 100


@dataclass(frozen=True)
class ApprovalGate:
    min_trades: int = 30
    min_closed_pnl_tao: float = 0.0
    min_ex_top1_pnl_tao: float = 0.0
    min_ex_top5_pnl_tao: float = 0.0
    min_profit_factor: float = 1.5
    max_top1_share_pct: float = 40.0
    allow_negative_median: bool = False


@dataclass(frozen=True)
class StrategyRobustness:
    strategy: str
    trades: int
    closed_trades: int
    open_trades: int
    gross_tao: float
    total_pnl_tao: float
    closed_pnl_tao: float
    open_pnl_tao: float
    roi_pct: float | None
    win_rate_pct: float | None
    median_return_pct: float | None
    avg_return_pct: float | None
    avg_win_tao: float | None
    avg_loss_tao: float | None
    profit_factor: float | None
    sharpe_like: float | None
    top1_pnl_tao: float
    top1_share_pct: float | None
    pnl_ex_top1_tao: float
    pnl_ex_top5_tao: float
    positive_months: int | None
    total_months: int | None
    approved_core: bool
    gate_failures: tuple[str, ...]


def _safe_pct(numerator: float, denominator: float) -> float | None:
    if denominator == 0:
        return None
    return numerator / denominator * 100


def _profit_factor(trades: list[Trade]) -> float | None:
    gross_profit = sum(t.pnl_tao for t in trades if t.pnl_tao > 0)
    gross_loss = abs(sum(t.pnl_tao for t in trades if t.pnl_tao < 0))
    if gross_profit == 0 and gross_loss == 0:
        return None
    if gross_loss == 0:
        return float("inf")
    return gross_profit / gross_loss


def _sharpe_like(trades: list[Trade]) -> float | None:
    returns = [t.pnl_tao / t.size_tao for t in trades if t.size_tao > 0]
    if len(returns) < 2:
        return None
    avg = mean(returns)
    variance = sum((r - avg) ** 2 for r in returns) / (len(returns) - 1)
    std = sqrt(variance)
    if std == 0:
        return None
    return avg / std * sqrt(52)


def _monthly_stats(trades: list[Trade]) -> tuple[int | None, int | None]:
    monthly: dict[str, float] = {}
    for trade in trades:
        if trade.entry_date is None:
            continue
        key = trade.entry_date.strftime("%Y-%m")
        monthly[key] = monthly.get(key, 0.0) + trade.pnl_tao
    if not monthly:
        return None, None
    return sum(1 for pnl in monthly.values() if pnl > 0), len(monthly)


def calculate_robustness(
    strategy: str,
    trades: Iterable[Trade],
    gate: ApprovalGate | None = None,
) -> StrategyRobustness:
    gate = gate or ApprovalGate()
    rows = list(trades)
    closed = [t for t in rows if t.status.lower() == "closed"]
    open_rows = [t for t in rows if t.status.lower() != "closed"]
    sorted_by_pnl = sorted(rows, key=lambda t: t.pnl_tao, reverse=True)

    total_pnl = sum(t.pnl_tao for t in rows)
    closed_pnl = sum(t.pnl_tao for t in closed)
    open_pnl = sum(t.pnl_tao for t in open_rows)
    gross = sum(t.size_tao for t in rows)
    wins = sum(1 for t in closed if t.pnl_tao > 0)
    returns = [t.return_pct for t in rows if t.return_pct is not None]
    winners = [t.pnl_tao for t in rows if t.pnl_tao > 0]
    losers = [t.pnl_tao for t in rows if t.pnl_tao <= 0]
    top1 = sorted_by_pnl[0].pnl_tao if sorted_by_pnl else 0.0
    ex_top1 = sum(t.pnl_tao for t in sorted_by_pnl[1:])
    ex_top5 = sum(t.pnl_tao for t in sorted_by_pnl[5:])
    pf = _profit_factor(rows)
    positive_months, total_months = _monthly_stats(rows)

    failures: list[str] = []
    if len(rows) < gate.min_trades:
        failures.append(f"trades<{gate.min_trades}")
    if closed_pnl <= gate.min_closed_pnl_tao:
        failures.append("closed_pnl<=0")
    if ex_top1 <= gate.min_ex_top1_pnl_tao:
        failures.append("ex_top1_pnl<=0")
    if ex_top5 <= gate.min_ex_top5_pnl_tao:
        failures.append("ex_top5_pnl<=0")
    if pf is None or pf < gate.min_profit_factor:
        failures.append(f"pf<{gate.min_profit_factor}")
    top1_share = _safe_pct(top1, total_pnl) if total_pnl > 0 else None
    if top1_share is not None and top1_share > gate.max_top1_share_pct:
        failures.append(f"top1_share>{gate.max_top1_share_pct:.0f}%")
    med_ret = median(returns) if returns else None
    if not gate.allow_negative_median and med_ret is not None and med_ret < 0:
        failures.append("median_return<0")

    return StrategyRobustness(
        strategy=strategy,
        trades=len(rows),
        closed_trades=len(closed),
        open_trades=len(open_rows),
        gross_tao=gross,
        total_pnl_tao=total_pnl,
        closed_pnl_tao=closed_pnl,
        open_pnl_tao=open_pnl,
        roi_pct=_safe_pct(total_pnl, gross),
        win_rate_pct=_safe_pct(wins, len(closed)) if closed else None,
        median_return_pct=med_ret,
        avg_return_pct=mean(returns) if returns else None,
        avg_win_tao=mean(winners) if winners else None,
        avg_loss_tao=mean(losers) if losers else None,
        profit_factor=pf,
        sharpe_like=_sharpe_like(rows),
        top1_pnl_tao=top1,
        top1_share_pct=top1_share,
        pnl_ex_top1_tao=ex_top1,
        pnl_ex_top5_tao=ex_top5,
        positive_months=positive_months,
        total_months=total_months,
        approved_core=len(failures) == 0,
        gate_failures=tuple(failures),
    )


def scale_trades(trades: Iterable[Trade], sizing: dict[str, float]) -> list[Trade]:
    """Rescale trades using each trade's realized return and a target size map."""
    scaled: list[Trade] = []
    for trade in trades:
        target_size = sizing.get(trade.strategy, trade.size_tao)
        realized_return = trade.pnl_tao / trade.size_tao if trade.size_tao else 0.0
        scaled.append(Trade(
            strategy=trade.strategy,
            netuid=trade.netuid,
            entry_date=trade.entry_date,
            size_tao=target_size,
            pnl_tao=realized_return * target_size,
            status=trade.status,
        ))
    return scaled


def cap_trade_returns(trades: Iterable[Trade], max_return_multiple: float) -> list[Trade]:
    """Cap upside for robustness tests, e.g. max_return_multiple=50 means +50x."""
    capped: list[Trade] = []
    for trade in trades:
        max_pnl = trade.size_tao * max_return_multiple
        capped.append(Trade(
            strategy=trade.strategy,
            netuid=trade.netuid,
            entry_date=trade.entry_date,
            size_tao=trade.size_tao,
            pnl_tao=min(trade.pnl_tao, max_pnl),
            status=trade.status,
        ))
    return capped


def apply_partial_take_profit(
    trade: Trade,
    take_profit_return: float,
    take_fraction: float,
) -> Trade:
    """Approximate taking part of a winner off at a fixed profit multiple."""
    if trade.size_tao <= 0:
        return trade
    realized_return = trade.pnl_tao / trade.size_tao
    if realized_return <= take_profit_return:
        return trade
    adjusted_return = (
        take_fraction * take_profit_return
        + (1 - take_fraction) * realized_return
    )
    return Trade(
        strategy=trade.strategy,
        netuid=trade.netuid,
        entry_date=trade.entry_date,
        size_tao=trade.size_tao,
        pnl_tao=adjusted_return * trade.size_tao,
        status=trade.status,
    )
