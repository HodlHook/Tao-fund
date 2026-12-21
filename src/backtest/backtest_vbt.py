"""
VectorBT Backtest — Trail-25 strategy with walk-forward validation.

Replaces the fixed-window evaluator.py with path-dependent trailing stop simulation.
Pulls raw data from PostgreSQL, aligns to daily DataFrames, runs VectorBT.

Three outputs per run:
  1. Full-history portfolio stats (Sharpe, Sortino, Calmar, max drawdown, win rate)
  2. Walk-forward stats across N rolling folds
  3. CSV trade log

Entry conditions (same as trade_simulator.py):
  - parabolic_score >= entry_score  (default 55)
  - flow_score      >= entry_flow   (default 60)
  - tao_reserve     <  50,000
  - 30d price change <= +5%  (not chasing an already-running move)

Exit: Trail-25 — trailing stop 25% below the highest price seen since entry.
      No fixed take-profit. VectorBT handles path-dependent stop natively.

Usage:
  python -m src.backtest.backtest_vbt
  python -m src.backtest.backtest_vbt --folds 5 --train-days 180 --test-days 60
  python -m src.backtest.backtest_vbt --no-walk-forward --no-csv
  python -m src.backtest.backtest_vbt --db-host localhost
"""

from __future__ import annotations

import argparse
import csv
import logging
import math
import sys
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import vectorbt as vbt
from sqlalchemy import create_engine, text

log = logging.getLogger(__name__)
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
    stream=sys.stdout,
)

# ── Constants ─────────────────────────────────────────────────────────────────
_DTAO_LAUNCH_DATE  = date(2025, 2, 14)
_DTAO_LAUNCH_BLOCK = 4_920_000
_BLOCKS_PER_DAY    = 7_200
_BLOCKS_PER_WEEK   = 7_200 * 7

ENTRY_SCORE      = 55
ENTRY_FLOW       = 60
ENTRY_POOL_MAX   = 50_000
ENTRY_FLAT_PCT   = 5.0    # 30d price change must be ≤ this %
TRAIL_STOP_PCT   = 0.25   # 25% trailing stop

OUTPUT_DIR = Path("data/backtest")


# ── DB helpers ────────────────────────────────────────────────────────────────

def _make_engine(db_host: str, db_port: int, db_user: str, db_pass: str, db_name: str):
    url = f"postgresql://{db_user}:{db_pass}@{db_host}:{db_port}/{db_name}"
    return create_engine(url, pool_pre_ping=True)


# ── Data loading ──────────────────────────────────────────────────────────────

def load_daily_prices(engine) -> pd.DataFrame:
    """
    Returns DataFrame: DatetimeIndex (daily) × columns=netuid, values=alpha_price_tao.
    One row per calendar day (last snapshot of that day per subnet).
    """
    log.info("Loading daily price data …")
    sql = """
        SELECT DISTINCT ON (netuid, day)
            netuid,
            ('2025-02-14'::date + ((block_number - 4920000) / 7200)::int) AS day,
            alpha_price_tao
        FROM subnet_pool_snapshots
        WHERE netuid != 0
          AND alpha_price_tao IS NOT NULL
          AND alpha_price_tao > 0
        ORDER BY netuid, day, block_number DESC
    """
    df = pd.read_sql(sql, engine)
    df["day"] = pd.to_datetime(df["day"])
    pivot = df.pivot(index="day", columns="netuid", values="alpha_price_tao")
    pivot.sort_index(inplace=True)
    log.info("  Prices: %d days × %d subnets", len(pivot), len(pivot.columns))
    return pivot


def load_daily_pool_reserves(engine) -> pd.DataFrame:
    """
    Returns DataFrame: DatetimeIndex (daily) × columns=netuid, values=tao_reserve.
    """
    log.info("Loading daily pool reserves …")
    sql = """
        SELECT DISTINCT ON (netuid, day)
            netuid,
            ('2025-02-14'::date + ((block_number - 4920000) / 7200)::int) AS day,
            tao_reserve
        FROM subnet_pool_snapshots
        WHERE netuid != 0
          AND tao_reserve IS NOT NULL
        ORDER BY netuid, day, block_number DESC
    """
    df = pd.read_sql(sql, engine)
    df["day"] = pd.to_datetime(df["day"])
    pivot = df.pivot(index="day", columns="netuid", values="tao_reserve")
    pivot.sort_index(inplace=True)
    return pivot


def load_weekly_scores(engine) -> pd.DataFrame:
    """
    Returns DataFrame: DatetimeIndex (weekly checkpoints) × columns=netuid,
    values = dict-like rows. We load as long-form and return all score columns.
    """
    log.info("Loading weekly scores …")
    sql = """
        SELECT block_number, netuid, parabolic_score, flow_score, flow_ema_slope
        FROM subnet_scores
        WHERE netuid != 0
        ORDER BY block_number, netuid
    """
    df = pd.read_sql(sql, engine)

    # Round block → weekly checkpoint, then convert to date
    df["checkpoint_block"] = (
        _DTAO_LAUNCH_BLOCK
        + ((df["block_number"] - _DTAO_LAUNCH_BLOCK) // _BLOCKS_PER_WEEK) * _BLOCKS_PER_WEEK
    )
    launch_ts = pd.Timestamp(_DTAO_LAUNCH_DATE)
    df["checkpoint_date"] = launch_ts + pd.to_timedelta(
        (df["checkpoint_block"] - _DTAO_LAUNCH_BLOCK) // _BLOCKS_PER_DAY, unit="D"
    )

    # Keep best parabolic_score per (checkpoint_date, netuid)
    df = (
        df.sort_values("parabolic_score", ascending=False)
          .drop_duplicates(subset=["checkpoint_date", "netuid"])
    )
    log.info("  Scores: %d checkpoints × %d unique subnets",
             df["checkpoint_date"].nunique(), df["netuid"].nunique())
    return df


# ── Signal construction ───────────────────────────────────────────────────────

def build_entry_signals(
    prices: pd.DataFrame,
    reserves: pd.DataFrame,
    scores: pd.DataFrame,
    entry_score: float = ENTRY_SCORE,
    entry_flow: float  = ENTRY_FLOW,
    pool_max: float    = ENTRY_POOL_MAX,
    flat_pct: float    = ENTRY_FLAT_PCT,
) -> pd.DataFrame:
    """
    Boolean DataFrame (same shape as prices): True on days where entry conditions are met.
    Entry is only allowed at weekly score checkpoints.
    """
    log.info("Building entry signals …")
    entries = pd.DataFrame(False, index=prices.index, columns=prices.columns)

    checkpoint_dates = scores["checkpoint_date"].unique()

    for cp_date in checkpoint_dates:
        if cp_date not in prices.index:
            continue

        cp_scores = scores[scores["checkpoint_date"] == cp_date].set_index("netuid")

        for netuid in prices.columns:
            if netuid not in cp_scores.index:
                continue

            row = cp_scores.loc[netuid]
            if float(row["parabolic_score"] or 0) < entry_score:
                continue
            if float(row["flow_score"] or 0) < entry_flow:
                continue

            # Pool size check
            if netuid in reserves.columns:
                reserve = reserves.loc[cp_date, netuid] if cp_date in reserves.index else None
                if reserve is None or pd.isna(reserve) or reserve >= pool_max:
                    continue
            else:
                continue

            # 30d price change check (not chasing a move already underway)
            price_now = prices.loc[cp_date, netuid]
            if pd.isna(price_now) or price_now <= 0:
                continue
            d_30ago = cp_date - pd.Timedelta(days=30)
            price_hist = prices.loc[:d_30ago, netuid].dropna()
            if price_hist.empty:
                continue
            price_30d_ago = price_hist.iloc[-1]
            if price_30d_ago <= 0:
                continue
            change_30d = (price_now - price_30d_ago) / price_30d_ago * 100
            if change_30d > flat_pct:
                continue

            entries.loc[cp_date, netuid] = True

    n_signals = entries.sum().sum()
    log.info("  Entry signals: %d across %d checkpoints", n_signals, len(checkpoint_dates))
    return entries


# ── VectorBT portfolio run ────────────────────────────────────────────────────

def run_portfolio(
    prices: pd.DataFrame,
    entries: pd.DataFrame,
    trail_stop: float = TRAIL_STOP_PCT,
    label: str = "Full history",
) -> vbt.Portfolio:
    """
    Run VectorBT with trailing stop. Returns Portfolio object.
    Sizes: 1 unit per signal (equal weight, think of it as 1 TAO per trade).
    """
    # Fill forward prices so VectorBT doesn't see NaN gaps as zero
    close = prices.ffill()

    pf = vbt.Portfolio.from_signals(
        close=close,
        entries=entries,
        exits=pd.DataFrame(False, index=close.index, columns=close.columns),
        sl_stop=trail_stop,
        sl_trail=True,
        init_cash=10_000,
        size=1.0,
        size_type="value",   # invest 1 TAO (cash unit) per trade
        fees=0.001,          # 0.1% per trade (AMM fee approximation)
        freq="1D",
        call_seq="auto",
    )
    return pf


def print_stats(pf: vbt.Portfolio, label: str = "") -> dict:
    """
    Print key metrics and return as dict.
    Uses direct attribute access on the grouped portfolio to avoid per-column averaging.
    """
    def _safe(val, fmt=None):
        try:
            v = float(val)
            if math.isnan(v) or math.isinf(v):
                return None
            return v
        except (TypeError, ValueError):
            return None

    trades_rec = pf.trades.records_readable
    n_trades   = len(trades_rec)
    n_winners  = int((trades_rec["PnL"] > 0).sum()) if n_trades > 0 else 0
    win_rate   = (n_winners / n_trades * 100) if n_trades > 0 else None

    # P&L series across all trades
    pnl_vals = trades_rec["PnL"].tolist() if n_trades > 0 else []
    gross_profit = sum(p for p in pnl_vals if p > 0)
    gross_loss   = abs(sum(p for p in pnl_vals if p < 0))
    profit_factor = (gross_profit / gross_loss) if gross_loss > 0 else None
    total_pnl   = sum(pnl_vals)

    # Returns series: use the total portfolio value series
    try:
        # Compute risk metrics from per-trade return distribution
        # (portfolio-value approach is misleading when cash dominates across 128 columns)
        rets = trades_rec["Return"].dropna().values  # fractional returns per trade

        total_invested_tao = n_trades * 1.0  # 1 TAO per trade
        total_return_pct = _safe(total_pnl / total_invested_tao * 100) if total_invested_tao > 0 else None

        # Sharpe on per-trade returns (assume ~weekly frequency = 52 periods/year)
        if len(rets) > 4:
            m, s = rets.mean(), rets.std(ddof=1)
            sharpe  = _safe((m / s) * math.sqrt(52)) if s > 0 else None
            neg_rets = rets[rets < 0]
            sd_neg  = neg_rets.std(ddof=1) if len(neg_rets) > 1 else 0
            sortino = _safe((m / sd_neg) * math.sqrt(52)) if sd_neg > 0 else None
        else:
            sharpe = sortino = None

        # Max drawdown on cumulative P&L curve (sorted by entry timestamp)
        trades_sorted = trades_rec.sort_values("Entry Timestamp")
        cum_pnl = trades_sorted["PnL"].cumsum()
        rolling_peak = cum_pnl.cummax()
        dd_series = cum_pnl - rolling_peak
        max_dd = _safe(dd_series.min())  # TAO terms (absolute)
        max_dd_pct = _safe(dd_series.min() / rolling_peak.max() * 100) if rolling_peak.max() > 0 else None

        # Calmar: annualised return / max_dd_pct
        if total_return_pct is not None and max_dd_pct is not None and max_dd_pct < 0:
            first_entry = pd.to_datetime(trades_sorted["Entry Timestamp"].iloc[0])
            last_exit   = pd.to_datetime(trades_sorted["Exit Timestamp"].iloc[-1])
            n_years = (last_exit - first_entry).days / 365.0
            ann_ret_pct = (total_return_pct / 100 + 1) ** (1 / n_years) - 1 if n_years > 0 else 0
            calmar = _safe(ann_ret_pct / abs(max_dd_pct / 100))
        else:
            calmar = None

    except Exception as exc:
        log.debug("Could not compute risk metrics: %s", exc)
        total_return_pct = sharpe = sortino = max_dd_pct = calmar = None
        max_dd_pct = None

    hdr = f"  [{label}]" if label else ""
    log.info("")
    log.info("─" * 60)
    log.info("PORTFOLIO STATS%s", hdr)
    log.info("─" * 60)
    log.info("  Total Trades   : %d  (%d winners, %d losers)",
             n_trades, n_winners, n_trades - n_winners)
    log.info("  Total P&L      : %+.4f TAO",  total_pnl)
    log.info("  Total Return   : %s", f"{total_return_pct:+.2f}%" if total_return_pct is not None else "n/a")
    log.info("  Sharpe Ratio   : %s", f"{sharpe:.3f}"   if sharpe   is not None else "n/a")
    log.info("  Sortino Ratio  : %s", f"{sortino:.3f}"  if sortino  is not None else "n/a")
    log.info("  Calmar Ratio   : %s", f"{calmar:.3f}"   if calmar   is not None else "n/a")
    log.info("  Max Drawdown   : %s", f"{max_dd_pct:.2f}%"  if max_dd_pct is not None else "n/a")
    log.info("  Win Rate       : %s", f"{win_rate:.1f}%" if win_rate is not None else "n/a")
    log.info("  Profit Factor  : %s", f"{profit_factor:.3f}" if profit_factor is not None else "n/a")
    log.info("─" * 60)

    # Best / worst 5 trades
    if n_trades > 0:
        _cols = ["Column", "Entry Timestamp", "Exit Timestamp", "PnL", "Return"]
        top5   = trades_rec.nlargest(5, "PnL")[_cols]
        worst5 = trades_rec.nsmallest(5, "PnL")[_cols]
        log.info("  Top 5 trades:")
        for _, r in top5.iterrows():
            log.info("    netuid=%-4s  entry=%-12s  exit=%-12s  PnL=%+.4f  ret=%+.1f%%",
                     r["Column"], str(r["Entry Timestamp"])[:10], str(r["Exit Timestamp"])[:10],
                     r["PnL"], r["Return"] * 100)
        log.info("  Worst 5 trades:")
        for _, r in worst5.iterrows():
            log.info("    netuid=%-4s  entry=%-12s  exit=%-12s  PnL=%+.4f  ret=%+.1f%%",
                     r["Column"], str(r["Entry Timestamp"])[:10], str(r["Exit Timestamp"])[:10],
                     r["PnL"], r["Return"] * 100)

    return {
        "label": label,
        "total_return_pct": total_return_pct,
        "sharpe": sharpe,
        "sortino": sortino,
        "calmar": calmar,
        "max_drawdown_pct": max_dd_pct,
        "win_rate_pct": win_rate,
        "total_trades": n_trades,
        "profit_factor": profit_factor,
        "total_pnl": total_pnl,
    }


# ── Walk-forward validation ───────────────────────────────────────────────────

def walk_forward(
    prices: pd.DataFrame,
    reserves: pd.DataFrame,
    scores: pd.DataFrame,
    n_folds: int   = 5,
    train_days: int = 180,
    test_days: int  = 60,
    entry_score: float = ENTRY_SCORE,
    entry_flow: float  = ENTRY_FLOW,
) -> list[dict]:
    """
    Rolling walk-forward: build entry signals only on data visible at each test window.
    Returns list of per-fold stats dicts.
    """
    all_dates = prices.index
    if len(all_dates) == 0:
        return []

    start = all_dates[0]
    end   = all_dates[-1]

    # Generate fold boundaries
    step_days = max((len(all_dates) - train_days) // max(n_folds, 1), test_days)
    folds = []
    for i in range(n_folds):
        train_start = start
        train_end   = start + pd.Timedelta(days=train_days + i * step_days)
        test_start  = train_end + pd.Timedelta(days=1)
        test_end    = test_start + pd.Timedelta(days=test_days - 1)
        if test_end > end:
            break
        folds.append((train_start, train_end, test_start, test_end))

    if not folds:
        log.warning("Not enough data for %d walk-forward folds — try fewer folds or shorter windows", n_folds)
        return []

    log.info("\nWalk-forward: %d folds, train=%dd, test=%dd", len(folds), train_days, test_days)
    fold_results = []

    for i, (train_start, train_end, test_start, test_end) in enumerate(folds):
        label = f"Fold {i+1}: test {test_start.date()} → {test_end.date()}"
        log.info("  %s", label)

        # Test window prices
        test_prices   = prices.loc[test_start:test_end]
        test_reserves = reserves.loc[test_start:test_end] if test_start in reserves.index else reserves.iloc[0:0]

        # Scores only from checkpoints within test window
        test_scores = scores[
            (scores["checkpoint_date"] >= test_start) &
            (scores["checkpoint_date"] <= test_end)
        ]

        if test_prices.empty or test_scores.empty:
            log.info("    No data for this fold — skipping")
            continue

        test_entries = build_entry_signals(
            test_prices, test_reserves, test_scores,
            entry_score=entry_score, entry_flow=entry_flow,
        )

        if test_entries.sum().sum() == 0:
            log.info("    No entry signals in test window — skipping")
            continue

        pf = run_portfolio(test_prices, test_entries, label=label)
        result = print_stats(pf, label=label)
        result["test_start"] = str(test_start.date())
        result["test_end"]   = str(test_end.date())
        fold_results.append(result)

    return fold_results


# ── Trade log CSV ─────────────────────────────────────────────────────────────

def save_trade_log(pf: vbt.Portfolio, output_dir: Path, suffix: str = "") -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    try:
        trades = pf.trades.records_readable
        if trades.empty:
            log.info("No trades to save.")
            return
        path = output_dir / f"vbt_trades{suffix}.csv"
        trades.to_csv(path, index=False)
        log.info("Trade log saved to %s (%d rows)", path, len(trades))
    except Exception as exc:
        log.warning("Could not save trade log: %s", exc)


def save_walk_forward_summary(fold_results: list[dict], output_dir: Path) -> None:
    if not fold_results:
        return
    output_dir.mkdir(parents=True, exist_ok=True)
    path = output_dir / "vbt_walk_forward.csv"
    fields = list(fold_results[0].keys())
    with open(path, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(fold_results)
    log.info("Walk-forward summary saved to %s", path)


# ── Walk-forward summary print ────────────────────────────────────────────────

def print_walk_forward_summary(fold_results: list[dict]) -> None:
    if not fold_results:
        return

    def _avg(key: str) -> float | None:
        vals = [r[key] for r in fold_results if r.get(key) is not None]
        return sum(vals) / len(vals) if vals else None

    log.info("")
    log.info("=" * 60)
    log.info("WALK-FORWARD SUMMARY (%d folds)", len(fold_results))
    log.info("=" * 60)
    log.info("  %-40s %8s %8s %8s", "Fold", "Sharpe", "Return%", "WinRate%")
    log.info("  " + "─" * 56)
    for r in fold_results:
        log.info(
            "  %-40s %8s %8s %8s",
            r["label"][:40],
            f"{r['sharpe']:.3f}"             if r.get("sharpe")           is not None else "n/a",
            f"{r['total_return_pct']:+.1f}"  if r.get("total_return_pct") is not None else "n/a",
            f"{r['win_rate_pct']:.1f}"        if r.get("win_rate_pct")     is not None else "n/a",
        )
    log.info("  " + "─" * 56)
    avg_sharpe = _avg("sharpe")
    avg_return = _avg("total_return_pct")
    avg_wr     = _avg("win_rate_pct")
    log.info(
        "  %-40s %8s %8s %8s",
        "AVERAGE",
        f"{avg_sharpe:.3f}" if avg_sharpe is not None else "n/a",
        f"{avg_return:+.1f}" if avg_return is not None else "n/a",
        f"{avg_wr:.1f}"      if avg_wr     is not None else "n/a",
    )
    log.info("=" * 60)


# ── Main ──────────────────────────────────────────────────────────────────────

def run(
    db_host: str    = "localhost",
    db_port: int    = 5432,
    db_user: str    = "tao",
    db_pass: str    = "",
    db_name: str    = "tao_fund",
    entry_score: float = ENTRY_SCORE,
    entry_flow: float  = ENTRY_FLOW,
    trail_stop: float  = TRAIL_STOP_PCT,
    n_folds: int    = 5,
    train_days: int = 180,
    test_days: int  = 60,
    walk_forward_enabled: bool = True,
    output_csv: bool  = True,
    output_dir: Path  = OUTPUT_DIR,
) -> None:
    engine = _make_engine(db_host, db_port, db_user, db_pass, db_name)

    prices   = load_daily_prices(engine)
    reserves = load_daily_pool_reserves(engine)
    scores   = load_weekly_scores(engine)

    # Align reserves to price index
    reserves = reserves.reindex(prices.index, method="ffill")

    # Build full-history entry signals
    entries = build_entry_signals(
        prices, reserves, scores,
        entry_score=entry_score, entry_flow=entry_flow,
    )

    # ── Full-history backtest ──────────────────────────────────────────────────
    log.info("\nRunning full-history Trail-25 backtest …")
    pf_full = run_portfolio(prices, entries, trail_stop=trail_stop)
    full_stats = print_stats(pf_full, label="Full history — Trail-25")

    if output_csv:
        save_trade_log(pf_full, output_dir, suffix="_full")

    # ── Walk-forward ──────────────────────────────────────────────────────────
    if walk_forward_enabled:
        fold_results = walk_forward(
            prices, reserves, scores,
            n_folds=n_folds,
            train_days=train_days,
            test_days=test_days,
            entry_score=entry_score,
            entry_flow=entry_flow,
        )
        print_walk_forward_summary(fold_results)
        if output_csv:
            save_walk_forward_summary(fold_results, output_dir)


# ── CLI ───────────────────────────────────────────────────────────────────────

def main() -> None:
    parser = argparse.ArgumentParser(description="VectorBT Trail-25 backtest")
    parser.add_argument("--db-host",       default="localhost")
    parser.add_argument("--db-port",       type=int, default=5432)
    parser.add_argument("--db-user",       default="tao")
    parser.add_argument("--db-name",       default="tao_fund")
    parser.add_argument("--entry-score",   type=float, default=ENTRY_SCORE)
    parser.add_argument("--entry-flow",    type=float, default=ENTRY_FLOW)
    parser.add_argument("--trail-stop",    type=float, default=TRAIL_STOP_PCT)
    parser.add_argument("--folds",         type=int,   default=5)
    parser.add_argument("--train-days",    type=int,   default=180)
    parser.add_argument("--test-days",     type=int,   default=60)
    parser.add_argument("--no-walk-forward", action="store_true")
    parser.add_argument("--no-csv",        action="store_true")
    parser.add_argument("--output-dir",    default="data/backtest")
    args = parser.parse_args()

    import os
    db_pass = os.environ.get("POSTGRES_PASSWORD", "")

    run(
        db_host=args.db_host,
        db_port=args.db_port,
        db_user=args.db_user,
        db_pass=db_pass,
        db_name=args.db_name,
        entry_score=args.entry_score,
        entry_flow=args.entry_flow,
        trail_stop=args.trail_stop,
        n_folds=args.folds,
        train_days=args.train_days,
        test_days=args.test_days,
        walk_forward_enabled=not args.no_walk_forward,
        output_csv=not args.no_csv,
        output_dir=Path(args.output_dir),
    )


if __name__ == "__main__":
    main()
