"""
Strategy C1 backtest — Crashed Giant Revival.

Signal fires when a subnet has crashed hard from its recent peak and is now
showing early recovery signs with pool inflow confirmation:

  - price < 20% of its 90-day rolling ATH  (down ≥80% = at floor)
  - 7d price change > 5%                   (price starting to revive)
  - 7d pool growth  > 5%                   (pool confirming the move)
  - 30d price range < 50%                  (stabilised before this week)
  - pool < 50,000 TAO                      (not a whale pool — still moveable)
  - tao_reserve > 1                        (exclude bad data rows)

Key difference from Strategy C:
  C  targets NEW small subnets at absolute floor prices (<3k TAO pool, tight range).
  C1 targets ESTABLISHED subnets that crashed 80%+ and are now forming a base.
  C1 opens up subnets 83-128 that launched at 2-10 TAO and dropped 95%+ — none
  would pass C's absolute 3k TAO pool cap or be caught by an absolute price floor.

Size: 0.5 TAO per trade (higher confidence than C — subnet is established)
Exit: trail-25 stop (same as A, N2, C)

Usage:
  python -m src.backtest.strategy_c1_backtest
  python -m src.backtest.strategy_c1_backtest --db-host localhost
  python -m src.backtest.strategy_c1_backtest --ath-pct 20 --pchg7 5 --rchg7 5
"""

from __future__ import annotations

import argparse
import logging
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import vectorbt as vbt
from sqlalchemy import create_engine

log = logging.getLogger(__name__)
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", stream=sys.stdout)

_DTAO_LAUNCH_DATE  = "2025-02-14"
_DTAO_LAUNCH_BLOCK = 4_920_000
_BLOCKS_PER_DAY    = 7_200
TRAIL_STOP         = 0.25
OUTPUT_DIR         = Path("data/backtest")
SIZE_C1            = 0.5   # TAO per trade (more established subnet → higher size)


# ── Data loading ──────────────────────────────────────────────────────────────

def _engine(host, port, user, pw, db):
    return create_engine(f"postgresql://{user}:{pw}@{host}:{port}/{db}", pool_pre_ping=True)


def load_prices(engine) -> pd.DataFrame:
    df = pd.read_sql("""
        SELECT DISTINCT ON (netuid, day)
            netuid,
            ('2025-02-14'::date + ((block_number-4920000)/7200)::int) AS day,
            alpha_price_tao
        FROM subnet_pool_snapshots
        WHERE netuid!=0 AND alpha_price_tao IS NOT NULL AND alpha_price_tao>0
        ORDER BY netuid, day, block_number DESC
    """, engine)
    df["day"] = pd.to_datetime(df["day"])
    return df.pivot(index="day", columns="netuid", values="alpha_price_tao").sort_index()


def load_reserves(engine, idx) -> pd.DataFrame:
    df = pd.read_sql("""
        SELECT DISTINCT ON (netuid, day)
            netuid,
            ('2025-02-14'::date + ((block_number-4920000)/7200)::int) AS day,
            tao_reserve
        FROM subnet_pool_snapshots
        WHERE netuid!=0 AND tao_reserve > 1
        ORDER BY netuid, day, block_number DESC
    """, engine)
    df["day"] = pd.to_datetime(df["day"])
    piv = df.pivot(index="day", columns="netuid", values="tao_reserve").sort_index()
    return piv.reindex(idx, method="ffill")


# ── Strategy C1 signal ────────────────────────────────────────────────────────

def _ema_floor(p: "pd.Series", i: int, floor_window: int = 30, ema_span: int = 7) -> float | None:
    """
    Rolling 30-day minimum smoothed with 7-day EMA up to index i (exclusive).
    Returns the EMA floor value, or None if insufficient data.
    """
    start = max(0, i - floor_window - ema_span - 5)
    sub   = p.iloc[start:i].dropna()
    if len(sub) < floor_window:
        return None
    # Build rolling-min series over the sub-window
    raw_mins = sub.rolling(floor_window, min_periods=floor_window // 2).min().dropna()
    if len(raw_mins) < 2:
        return None
    alpha = 2.0 / (ema_span + 1)
    ema   = float(raw_mins.iloc[0])
    for v in raw_mins.iloc[1:]:
        ema = float(v) * alpha + ema * (1 - alpha)
    return ema


def build_strategy_c1(
    prices: pd.DataFrame,
    reserves: pd.DataFrame,
    floor_pct_above: float = 30.0,  # price within this % above the EMA floor
    pchg7_min: float = 5.0,
    rchg7_min: float = 5.0,
    range30_max: float = 50.0,
    pool_max_tao: float = 50_000.0,
) -> pd.DataFrame:
    """
    Return boolean DataFrame (same shape as prices) where True = enter.

    Signal: price is near its rolling support floor (just bounced) AND
            pool is confirming with inflows.

    Floor = 30-day rolling minimum price, smoothed with 7-day EMA.
    Entry condition: price is within floor_pct_above% above this floor.
    This tracks where price ACTUALLY stabilised — not where it fell from.
    Works at any price level (subnet 1 at 0.010, Targon at 0.04, etc.)
    """
    entries = pd.DataFrame(False, index=prices.index, columns=prices.columns)
    n_signals = 0

    for netuid in prices.columns:
        p = prices[netuid].dropna()
        r = reserves[netuid].dropna() if netuid in reserves.columns else pd.Series(dtype=float)

        if len(p) < 45:
            continue

        r_aligned = r.reindex(p.index, method="ffill")

        for i in range(40, len(p)):
            t = p.index[i]

            p0 = float(p.iloc[i])
            if p0 <= 0:
                continue

            # Pool filter (cheap check first)
            res = float(r_aligned.iloc[i]) if not pd.isna(r_aligned.iloc[i]) else None
            if res is None or res > pool_max_tao:
                continue

            # Floor check: price within floor_pct_above% above EMA floor
            floor = _ema_floor(p, i)
            if floor is None or floor <= 0:
                continue
            pct_above_floor = (p0 - floor) / floor * 100
            if pct_above_floor > floor_pct_above or pct_above_floor < 0:
                continue

            # 7d price change
            p7 = float(p.iloc[i - 7]) if i >= 7 and not pd.isna(p.iloc[i - 7]) else None
            if p7 is None or p7 <= 0:
                continue
            pchg7 = (p0 - p7) / p7 * 100
            if pchg7 < pchg7_min:
                continue

            # 7d pool change
            r7 = float(r_aligned.iloc[i - 7]) if i >= 7 and not pd.isna(r_aligned.iloc[i - 7]) else None
            if r7 is None or r7 <= 0:
                continue
            rchg7 = (res - r7) / r7 * 100
            if rchg7 < rchg7_min:
                continue

            # 30d range (prior 30 days, excluding today)
            w30 = p.iloc[max(0, i - 31): i - 1]
            if len(w30) < 14:
                continue
            low30  = float(w30.min())
            high30 = float(w30.max())
            if low30 <= 0:
                continue
            range30 = (high30 - low30) / low30 * 100
            if range30 > range30_max:
                continue

            entries.loc[t, netuid] = True
            n_signals += 1

    log.info("Strategy C1 signals: %d total", n_signals)
    return entries


# ── Run portfolio ─────────────────────────────────────────────────────────────

def run_strategy_c1(
    prices: pd.DataFrame,
    entries_c1: pd.DataFrame,
    size: float = SIZE_C1,
) -> tuple[pd.DataFrame, object]:
    close   = prices.ffill()
    size_df = pd.DataFrame(size, index=close.index, columns=close.columns)

    pf = vbt.Portfolio.from_signals(
        close=close,
        entries=entries_c1,
        exits=pd.DataFrame(False, index=close.index, columns=close.columns),
        sl_stop=TRAIL_STOP,
        sl_trail=True,
        init_cash=10_000,
        size=size_df,
        size_type="value",
        fees=0.001,
        freq="1D",
        call_seq="auto",
    )

    tr = pf.trades.records_readable.copy()
    return tr, pf


# ── Stats ─────────────────────────────────────────────────────────────────────

def trade_stats(tr: pd.DataFrame) -> dict:
    n = len(tr)
    if n == 0:
        return {"trades": 0}
    wins    = int((tr["PnL"] > 0).sum())
    gross_p = tr[tr["PnL"] > 0]["PnL"].sum()
    gross_l = abs(tr[tr["PnL"] < 0]["PnL"].sum())
    pf      = gross_p / gross_l if gross_l > 0 else float("inf")
    pnl     = tr["PnL"].sum()
    rets    = tr["Return"].dropna().values
    m, s    = rets.mean(), (rets.std(ddof=1) if len(rets) > 1 else 0)
    sharpe  = (m / s) * math.sqrt(52) if s > 0 else None
    neg     = rets[rets < 0]
    sd_neg  = neg.std(ddof=1) if len(neg) > 1 else 0
    sortino = (m / sd_neg) * math.sqrt(52) if sd_neg > 0 else None
    pct_10x = int((tr["Return"] >= 9).sum())
    pct_5x  = int((tr["Return"] >= 4).sum())
    pct_2x  = int((tr["Return"] >= 1).sum())
    return {
        "trades": n, "wins": wins, "win_rate": wins / n * 100,
        "total_pnl": pnl, "profit_factor": pf,
        "sharpe": sharpe, "sortino": sortino,
        "median_ret": float(np.median(rets)) * 100,
        "avg_win_ret": float(rets[rets > 0].mean()) * 100 if (rets > 0).any() else 0,
        "avg_loss_ret": float(rets[rets < 0].mean()) * 100 if (rets < 0).any() else 0,
        "best_trade_pnl": float(tr["PnL"].max()),
        "best_trade_ret": float(tr["Return"].max()) * 100,
        "trades_2x_plus": pct_2x,
        "trades_5x_plus": pct_5x,
        "trades_10x_plus": pct_10x,
    }


def print_stats(stats: dict, label: str) -> None:
    if stats.get("trades", 0) == 0:
        print(f"  {label}: no trades")
        return
    sharpe_s  = f"{stats['sharpe']:.3f}" if stats.get("sharpe") else "n/a"
    sortino_s = f"{stats['sortino']:.2f}" if stats.get("sortino") else "n/a"
    pf_s      = f"{stats['profit_factor']:.2f}" if stats["profit_factor"] != float("inf") else "∞"

    print(f"\n{'─'*70}")
    print(f"  {label}")
    print(f"{'─'*70}")
    print(f"  Trades:       {stats['trades']}  (wins: {stats['wins']}  win rate: {stats['win_rate']:.1f}%)")
    print(f"  Total P&L:    {stats['total_pnl']:+.2f} TAO")
    print(f"  Profit factor: {pf_s}")
    print(f"  Sharpe:       {sharpe_s}   Sortino: {sortino_s}")
    print(f"  Median ret:   {stats['median_ret']:+.1f}%")
    print(f"  Avg win:      {stats['avg_win_ret']:+.1f}%   Avg loss: {stats['avg_loss_ret']:+.1f}%")
    print(f"  Best trade:   {stats['best_trade_ret']:+.1f}% ({stats['best_trade_pnl']:+.2f} TAO)")
    print(f"  2x+ trades:   {stats['trades_2x_plus']}")
    print(f"  5x+ trades:   {stats['trades_5x_plus']}")
    print(f"  10x+ trades:  {stats['trades_10x_plus']}")


# ── Main ──────────────────────────────────────────────────────────────────────

def run(
    db_host="localhost", db_port=5432,
    db_user="tao", db_pass="", db_name="tao_fund",
    floor_pct: float = 30.0,
    pchg7: float     = 5.0,
    rchg7: float     = 5.0,
    range30: float   = 50.0,
    pool_max: float  = 50_000.0,
    size: float      = SIZE_C1,
    save_trades: bool = True,
):
    eng = _engine(db_host, db_port, db_user, db_pass, db_name)

    log.info("Loading data…")
    prices   = load_prices(eng)
    reserves = load_reserves(eng, prices.index)
    log.info("Prices: %d days × %d subnets", len(prices), len(prices.columns))

    log.info("Building Strategy C1 signals (price within %.0f%% of EMA floor pchg7>%.0f%% rchg7>%.0f%% range<%.0f%% pool<%.0f TAO)…",
             floor_pct, pchg7, rchg7, range30, pool_max)
    entries_c1 = build_strategy_c1(prices, reserves, floor_pct, pchg7, rchg7, range30, pool_max)
    n_signals  = int(entries_c1.sum().sum())
    n_subnets  = int((entries_c1.sum(axis=0) > 0).sum())
    log.info("Signals: %d total across %d subnets", n_signals, n_subnets)

    log.info("Running VectorBT backtest…")
    tr, pf = run_strategy_c1(prices, entries_c1, size=size)
    log.info("Trades generated: %d", len(tr))

    stats = trade_stats(tr)

    print(f"\n{'='*70}")
    print(f"STRATEGY C1 — CRASHED GIANT REVIVAL BACKTEST (v2: EMA floor)")
    print(f"Signal: price within {floor_pct:.0f}% of 30d-min EMA floor + pchg7>{pchg7:.0f}% + rchg7>{rchg7:.0f}% + range30<{range30:.0f}% + pool<{pool_max:.0f} TAO")
    print(f"Size: {size} TAO/trade   Exit: Trail-25")
    print(f"{'='*70}")
    print_stats(stats, f"Strategy C1  ({size} TAO/trade)")

    if len(tr) > 0:
        tr2 = tr.copy()
        tr2["month"] = pd.to_datetime(tr2["Entry Timestamp"]).dt.to_period("M")
        monthly = tr2.groupby("month")["PnL"].sum()
        print(f"\n── Monthly P&L ──────────────────────────────────────────────────")
        for month, val in monthly.items():
            bar  = "█" * min(int(abs(val) * 2), 40)
            sign = "+" if val >= 0 else "-"
            print(f"  {month}  {sign}{abs(val):>7.2f} TAO  {sign}{bar}")
        pos_mo = int((monthly > 0).sum())
        print(f"\n  Positive months: {pos_mo}/{len(monthly)}")

        print(f"\n── Top 10 trades ────────────────────────────────────────────────")
        top = tr.nlargest(10, "Return")[
            ["Column", "Entry Timestamp", "Exit Timestamp", "Avg Entry Price",
             "Avg Exit Price", "Return", "PnL", "Status"]
        ]
        for _, row in top.iterrows():
            ret_pct = float(row["Return"]) * 100
            print(f"  netuid={int(row['Column'])} {str(row['Entry Timestamp'])[:10]}→"
                  f"{str(row['Exit Timestamp'])[:10]}  "
                  f"ret={ret_pct:+.0f}%  P&L={float(row['PnL']):+.2f} TAO  [{row['Status']}]")

    if save_trades and len(tr) > 0:
        OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
        out_path = OUTPUT_DIR / "strategy_c1_trades.csv"
        tr.to_csv(out_path, index=False)
        log.info("Saved trades to %s", out_path)

    return tr, stats


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--db-host",   default="localhost")
    parser.add_argument("--db-port",   type=int,   default=5432)
    parser.add_argument("--db-user",   default="tao")
    parser.add_argument("--db-name",   default="tao_fund")
    parser.add_argument("--floor-pct",  type=float, default=30.0,    help="Max %% price above EMA floor")
    parser.add_argument("--pchg7",      type=float, default=5.0,     help="Min 7d price change %%")
    parser.add_argument("--rchg7",      type=float, default=5.0,     help="Min 7d pool growth %%")
    parser.add_argument("--range30",    type=float, default=50.0,    help="Max 30d price range %%")
    parser.add_argument("--pool-max",   type=float, default=50_000.0, help="Max pool size TAO")
    parser.add_argument("--size",       type=float, default=0.5,     help="TAO per trade")
    args = parser.parse_args()
    import os
    run(
        db_host=args.db_host, db_port=args.db_port,
        db_user=args.db_user,
        db_pass=os.environ.get("POSTGRES_PASSWORD", ""),
        db_name=args.db_name,
        floor_pct=args.floor_pct, pchg7=args.pchg7, rchg7=args.rchg7,
        range30=args.range30, pool_max=args.pool_max, size=args.size,
    )


if __name__ == "__main__":
    main()
