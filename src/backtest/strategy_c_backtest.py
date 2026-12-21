"""
Strategy C backtest — Sleeping Giant / Hockey Stick.

Signal fires when a subnet shows price + pool acceleration from a compressed base:
  - 7d price change > 8%   (price just started moving)
  - 7d pool growth  > 5%   (TAO flowing in confirming the move)
  - 30d price range < 40%  (was coiled / flat before this week)
  - pool < 3000 TAO        (small enough to have room to run)
  - tao_reserve > 1        (exclude bad data rows)

Size: 0.5 TAO per trade
Exit: trail-25 stop (same as A and N2)

Why standalone is viable even at ~13% precision:
  10 × 0.5 TAO × -25% loss = -1.25 TAO
  1 × 0.5 TAO × 50x = +25 TAO
  Net: +23.75 TAO from 11 trades

Usage:
  python -m src.backtest.strategy_c_backtest
  python -m src.backtest.strategy_c_backtest --db-host localhost
  python -m src.backtest.strategy_c_backtest --pchg7 8 --rchg7 5 --range40 40 --pool-max 3000
"""

from __future__ import annotations

import argparse
import logging
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from sqlalchemy import create_engine

log = logging.getLogger(__name__)
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", stream=sys.stdout)

_DTAO_LAUNCH_DATE  = "2025-02-14"
_DTAO_LAUNCH_BLOCK = 4_920_000
_BLOCKS_PER_DAY    = 7_200
TRAIL_STOP         = 0.25
OUTPUT_DIR         = Path("data/backtest")
SIZE_C             = 0.5   # TAO per trade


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
    """Load tao_reserve — only correct rows (> 1 TAO to exclude bad pipeline data)."""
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


# ── Strategy C signal ─────────────────────────────────────────────────────────

def build_strategy_c(
    prices: pd.DataFrame,
    reserves: pd.DataFrame,
    pchg7_min: float  = 8.0,
    rchg7_min: float  = 5.0,
    range30_max: float = 40.0,
    pool_max_tao: float = 3000.0,
) -> pd.DataFrame:
    """
    Return a boolean DataFrame (same shape as prices) where True = enter.

    Signal: price just broke up this week (pchg7 > threshold) AND
            pool also growing (rchg7 > threshold) AND
            price was coiled/flat before (30d range tight) AND
            pool is small enough to move.
    """
    entries = pd.DataFrame(False, index=prices.index, columns=prices.columns)
    n_signals = 0

    for netuid in prices.columns:
        p = prices[netuid].dropna()
        r = reserves[netuid].dropna() if netuid in reserves.columns else pd.Series(dtype=float)

        if len(p) < 35:
            continue

        # Align reserve to price index
        r_aligned = r.reindex(p.index, method="ffill")

        for i in range(32, len(p)):
            t = p.index[i]

            p0 = float(p.iloc[i])
            if p0 <= 0:
                continue

            # Pool filter first (cheap)
            res = float(r_aligned.iloc[i]) if not pd.isna(r_aligned.iloc[i]) else None
            if res is None or res > pool_max_tao:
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

            # 30d range (prior 30 days, not including today)
            window = p.iloc[max(0, i - 31): i - 1]
            if len(window) < 14:
                continue
            low30  = float(window.min())
            high30 = float(window.max())
            if low30 <= 0:
                continue
            range30 = (high30 - low30) / low30 * 100

            if range30 > range30_max:
                continue

            entries.loc[t, netuid] = True
            n_signals += 1

    log.info("Strategy C signals: %d total", n_signals)
    return entries


# ── Run portfolio ─────────────────────────────────────────────────────────────

def run_strategy_c(
    prices: pd.DataFrame,
    entries_c: pd.DataFrame,
    size: float = SIZE_C,
) -> tuple[pd.DataFrame, dict]:
    import vectorbt as vbt

    close  = prices.ffill()
    size_df = pd.DataFrame(size, index=close.index, columns=close.columns)

    pf = vbt.Portfolio.from_signals(
        close=close,
        entries=entries_c,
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


def simulate_strategy_c_simple(
    prices: pd.DataFrame,
    entries_c: pd.DataFrame,
    size: float = SIZE_C,
    trail_stop: float = TRAIL_STOP,
    fee: float = 0.001,
) -> pd.DataFrame:
    """Deterministic one-position-per-subnet trail-stop simulator.

    This avoids relying on VectorBT for generating chart/portfolio trade rows.
    It intentionally mirrors the live constraint that a subnet cannot receive
    duplicate entries while an earlier position is still open.
    """
    close = prices.ffill()
    records: list[dict] = []

    for netuid in close.columns:
        series = close[netuid].dropna()
        if series.empty or netuid not in entries_c.columns:
            continue
        entries = entries_c[netuid].reindex(series.index, fill_value=False)

        in_trade = False
        entry_date = None
        entry_price = 0.0
        peak = 0.0

        for current_date, price_raw in series.items():
            price = float(price_raw)
            if price <= 0:
                continue

            if not in_trade:
                if bool(entries.loc[current_date]):
                    in_trade = True
                    entry_date = current_date
                    entry_price = price
                    peak = price
                continue

            if price > peak:
                peak = price
            if price <= peak * (1 - trail_stop):
                net_return = (price * (1 - fee)) / (entry_price * (1 + fee)) - 1
                records.append({
                    "Column": int(netuid),
                    "Entry Timestamp": entry_date,
                    "Exit Timestamp": current_date,
                    "Avg Entry Price": entry_price,
                    "Avg Exit Price": price,
                    "Return": net_return,
                    "PnL": net_return * size,
                    "Status": "Closed",
                })
                in_trade = False
                entry_date = None
                entry_price = 0.0
                peak = 0.0

        if in_trade and entry_date is not None:
            last_date = series.index[-1]
            last_price = float(series.iloc[-1])
            net_return = (last_price * (1 - fee)) / (entry_price * (1 + fee)) - 1
            records.append({
                "Column": int(netuid),
                "Entry Timestamp": entry_date,
                "Exit Timestamp": last_date,
                "Avg Entry Price": entry_price,
                "Avg Exit Price": last_price,
                "Return": net_return,
                "PnL": net_return * size,
                "Status": "Open",
            })

    return pd.DataFrame.from_records(records)


# ── Stats ─────────────────────────────────────────────────────────────────────

def trade_stats(tr: pd.DataFrame) -> dict:
    n = len(tr)
    if n == 0:
        return {"trades": 0}
    wins     = int((tr["PnL"] > 0).sum())
    gross_p  = tr[tr["PnL"] > 0]["PnL"].sum()
    gross_l  = abs(tr[tr["PnL"] < 0]["PnL"].sum())
    pf       = gross_p / gross_l if gross_l > 0 else float("inf")
    pnl      = tr["PnL"].sum()
    rets     = tr["Return"].dropna().values
    m, s     = rets.mean(), (rets.std(ddof=1) if len(rets) > 1 else 0)
    sharpe   = (m / s) * math.sqrt(52) if s > 0 else None
    neg      = rets[rets < 0]
    sd_neg   = neg.std(ddof=1) if len(neg) > 1 else 0
    sortino  = (m / sd_neg) * math.sqrt(52) if sd_neg > 0 else None
    # Distribution of returns
    pct_10x  = int((tr["Return"] >= 9).sum())   # ≥10x (Return of 9 = 900%)
    pct_5x   = int((tr["Return"] >= 4).sum())
    pct_2x   = int((tr["Return"] >= 1).sum())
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
    pchg7: float = 8.0,
    rchg7: float = 5.0,
    range30: float = 40.0,
    pool_max: float = 3000.0,
    size: float = SIZE_C,
    save_trades: bool = True,
    engine_name: str = "simple",
):
    eng = _engine(db_host, db_port, db_user, db_pass, db_name)

    log.info("Loading data…")
    prices   = load_prices(eng)
    reserves = load_reserves(eng, prices.index)
    log.info("Prices: %d days × %d subnets", len(prices), len(prices.columns))

    log.info("Building Strategy C signals (pchg7>%.0f%% rchg7>%.0f%% range<%.0f%% pool<%.0f TAO)…",
             pchg7, rchg7, range30, pool_max)
    entries_c = build_strategy_c(prices, reserves, pchg7, rchg7, range30, pool_max)
    n_signals = int(entries_c.sum().sum())
    n_subnets = int((entries_c.sum(axis=0) > 0).sum())
    log.info("Signals: %d total across %d subnets", n_signals, n_subnets)

    if engine_name == "vectorbt":
        log.info("Running VectorBT backtest…")
        tr, _pf = run_strategy_c(prices, entries_c, size=size)
    else:
        log.info("Running simple trail-stop simulation…")
        tr = simulate_strategy_c_simple(prices, entries_c, size=size)
    log.info("Trades generated: %d", len(tr))

    stats = trade_stats(tr)

    print(f"\n{'='*70}")
    print(f"STRATEGY C — SLEEPING GIANT / HOCKEY STICK BACKTEST")
    print(f"Signal: pchg7>{pchg7:.0f}% + rchg7>{rchg7:.0f}% + range30<{range30:.0f}% + pool<{pool_max:.0f} TAO")
    print(f"Size: {size} TAO/trade   Exit: Trail-25")
    print(f"{'='*70}")
    print_stats(stats, f"Strategy C  ({size} TAO/trade)")

    # Monthly breakdown
    if len(tr) > 0:
        tr2 = tr.copy()
        tr2["month"] = pd.to_datetime(tr2["Entry Timestamp"]).dt.to_period("M")
        monthly = tr2.groupby("month")["PnL"].sum()
        print(f"\n── Monthly P&L ──────────────────────────────────────────────────")
        for month, val in monthly.items():
            bar = "█" * min(int(abs(val) * 4), 40)
            sign = "+" if val >= 0 else "-"
            print(f"  {month}  {sign}{abs(val):>7.2f} TAO  {sign}{bar}")
        pos_mo = int((monthly > 0).sum())
        print(f"\n  Positive months: {pos_mo}/{len(monthly)}")

        # Top 10 trades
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

    # Save
    if save_trades and len(tr) > 0:
        OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
        out_path = OUTPUT_DIR / "strategy_c_trades.csv"
        tr.to_csv(out_path, index=False)
        log.info("Saved trades to %s", out_path)

    return tr, stats


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--db-host",  default="localhost")
    parser.add_argument("--db-port",  type=int,   default=5432)
    parser.add_argument("--db-user",  default="tao")
    parser.add_argument("--db-name",  default="tao_fund")
    parser.add_argument("--pchg7",    type=float, default=8.0,    help="Min 7d price change %%")
    parser.add_argument("--rchg7",    type=float, default=5.0,    help="Min 7d pool growth %%")
    parser.add_argument("--range30",  type=float, default=40.0,   help="Max 30d price range %%")
    parser.add_argument("--pool-max", type=float, default=3000.0, help="Max pool size TAO")
    parser.add_argument("--size",     type=float, default=SIZE_C, help="TAO per trade")
    parser.add_argument("--engine", choices=["simple", "vectorbt"], default="simple")
    args = parser.parse_args()
    import os
    run(
        db_host=args.db_host, db_port=args.db_port,
        db_user=args.db_user,
        db_pass=os.environ.get("POSTGRES_PASSWORD", ""),
        db_name=args.db_name,
        pchg7=args.pchg7, rchg7=args.rchg7,
        range30=args.range30, pool_max=args.pool_max,
        size=args.size,
        engine_name=args.engine,
    )


if __name__ == "__main__":
    main()
