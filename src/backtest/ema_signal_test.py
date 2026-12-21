"""
Flow EMA Standalone Signal Test — Step 2 of the Validation Sprint.

Question: does flow_ema_slope > 0 at a weekly checkpoint predict better
          30d forward returns than slope <= 0?

If slope > 0 significantly outperforms slope <= 0, it deserves more than
the current 15% weight in the scoring model.

Method:
  1. Split every scored (checkpoint, subnet) pair into:
       - POSITIVE group: flow_ema_slope > 0
       - NEGATIVE group: flow_ema_slope <= 0 (or NULL)
  2. Compute 30d forward return for each
  3. Compare: mean, median, hit rate (100%+ gain), Sharpe, lift ratio
  4. Also test as VectorBT strategy: enter when slope > 0, Trail-25 exit
  5. Save results + a CSV for charting

Usage:
  python -m src.backtest.ema_signal_test
  python -m src.backtest.ema_signal_test --db-host localhost
  python -m src.backtest.ema_signal_test --forward-days 30 --forward-days 60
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

_DTAO_LAUNCH_DATE  = date(2025, 2, 14)
_DTAO_LAUNCH_BLOCK = 4_920_000
_BLOCKS_PER_DAY    = 7_200
_BLOCKS_PER_WEEK   = 7_200 * 7
_PARABOLIC_THRESHOLD = 1.0   # 100% gain = "parabolic"
TRAIL_STOP_PCT = 0.25
OUTPUT_DIR = Path("data/backtest")


def _make_engine(host, port, user, password, dbname):
    return create_engine(
        f"postgresql://{user}:{password}@{host}:{port}/{dbname}",
        pool_pre_ping=True,
    )


# ── Data loading ──────────────────────────────────────────────────────────────

_EMA_HALF_LIFE_DAYS = 30
_EMA_ALPHA = 1.0 - math.exp(-math.log(2) / _EMA_HALF_LIFE_DAYS)   # ≈ 0.02286
_EMA_LOOKBACK_DAYS = 90


def load_scores_with_ema(engine) -> pd.DataFrame:
    """
    Load all scored checkpoints.
    EMA slope is RECOMPUTED from raw pool snapshots (not from subnet_scores)
    because historical backtest rows predate Phase 4 and lack EMA data.
    """
    sql = """
        SELECT
            block_number, netuid,
            parabolic_score, flow_score
        FROM subnet_scores
        WHERE netuid != 0
        ORDER BY block_number, netuid
    """
    df = pd.read_sql(sql, engine)

    launch_ts = pd.Timestamp(_DTAO_LAUNCH_DATE)
    df["checkpoint_block"] = (
        _DTAO_LAUNCH_BLOCK
        + ((df["block_number"] - _DTAO_LAUNCH_BLOCK) // _BLOCKS_PER_WEEK) * _BLOCKS_PER_WEEK
    )
    df["checkpoint_date"] = launch_ts + pd.to_timedelta(
        (df["checkpoint_block"] - _DTAO_LAUNCH_BLOCK) // _BLOCKS_PER_DAY, unit="D"
    )
    df = (
        df.sort_values("parabolic_score", ascending=False)
          .drop_duplicates(subset=["checkpoint_date", "netuid"])
          .reset_index(drop=True)
    )
    log.info("Scores loaded: %d rows (%d checkpoints × avg %.0f subnets)",
             len(df), df["checkpoint_date"].nunique(),
             len(df) / df["checkpoint_date"].nunique())
    return df


def compute_ema_slopes_from_pool(engine, daily_prices: pd.DataFrame) -> pd.DataFrame:
    """
    Compute 30-day half-life EMA slope for every (date, netuid) using raw pool data.
    Returns DataFrame: date (DatetimeIndex), netuid, ema_value, ema_slope.

    Slope = (ema_today - ema_7days_ago) / 7
    Positive slope = accelerating inflows.
    """
    log.info("Computing EMA slopes from raw pool data (90-day lookback) …")

    # Use the daily price index as our tao_reserve proxy (prices already loaded)
    # But we need tao_reserve, not alpha_price. Load it separately.
    sql = """
        SELECT DISTINCT ON (netuid, day)
            netuid,
            ('2025-02-14'::date + ((block_number - 4920000) / 7200)::int) AS day,
            tao_reserve
        FROM subnet_pool_snapshots
        WHERE netuid != 0 AND tao_reserve IS NOT NULL AND tao_reserve > 0
        ORDER BY netuid, day, block_number DESC
    """
    df = pd.read_sql(sql, engine)
    df["day"] = pd.to_datetime(df["day"])
    reserves = df.pivot(index="day", columns="netuid", values="tao_reserve").sort_index()

    records = []
    for netuid in reserves.columns:
        series = reserves[netuid].dropna().sort_index()
        if len(series) < 2:
            continue

        # Daily flow deltas
        flows = series.diff().dropna()
        if flows.empty:
            continue

        # Apply EMA over flows
        ema_vals = {}
        prev_ema = flows.iloc[0]
        for day, flow in flows.items():
            prev_ema = _EMA_ALPHA * flow + (1 - _EMA_ALPHA) * prev_ema
            ema_vals[day] = prev_ema

        ema_series = pd.Series(ema_vals)

        # Compute 7-day slope at each date
        for i, (day, ema_now) in enumerate(ema_series.items()):
            if i < 7:
                slope = None
            else:
                ema_7ago = ema_series.iloc[i - 7]
                slope = (ema_now - ema_7ago) / 7.0
            records.append({"day": day, "netuid": netuid, "ema": ema_now, "slope": slope})

    result = pd.DataFrame(records)
    log.info("EMA computed: %d (date, netuid) pairs", len(result))
    return result


def load_daily_prices(engine) -> pd.DataFrame:
    """DatetimeIndex × netuid → alpha_price_tao."""
    sql = """
        SELECT DISTINCT ON (netuid, day)
            netuid,
            ('2025-02-14'::date + ((block_number - 4920000) / 7200)::int) AS day,
            alpha_price_tao
        FROM subnet_pool_snapshots
        WHERE netuid != 0
          AND alpha_price_tao IS NOT NULL AND alpha_price_tao > 0
        ORDER BY netuid, day, block_number DESC
    """
    df = pd.read_sql(sql, engine)
    df["day"] = pd.to_datetime(df["day"])
    return df.pivot(index="day", columns="netuid", values="alpha_price_tao").sort_index()


# ── Forward return computation ────────────────────────────────────────────────

def attach_forward_returns(
    scores: pd.DataFrame,
    prices: pd.DataFrame,
    forward_days_list: list[int],
) -> pd.DataFrame:
    """
    For each (checkpoint_date, netuid) row, look up alpha price at entry
    and at +N days forward. Attach return_Nd columns.
    """
    log.info("Computing forward returns for windows: %s …", forward_days_list)
    result = scores.copy()

    for fwd in forward_days_list:
        col = f"return_{fwd}d"
        rets = []
        for _, row in result.iterrows():
            cp   = row["checkpoint_date"]
            nid  = row["netuid"]

            if nid not in prices.columns:
                rets.append(None)
                continue

            p_series = prices[nid].dropna()

            # entry price: closest to checkpoint
            entry_candidates = p_series.loc[:cp]
            if entry_candidates.empty:
                rets.append(None)
                continue
            entry_price = entry_candidates.iloc[-1]

            # exit price: closest to cp + fwd days (within 5-day tolerance)
            exit_target = cp + pd.Timedelta(days=fwd)
            window = p_series.loc[exit_target - pd.Timedelta(days=5) : exit_target + pd.Timedelta(days=5)]
            if window.empty:
                rets.append(None)
                continue
            # pick the closest date
            exit_price = window.iloc[abs(window.index - exit_target).argmin()]

            if entry_price <= 0:
                rets.append(None)
            else:
                rets.append((exit_price / entry_price - 1) * 100)
        result[col] = rets

    return result


# ── Statistical helpers ───────────────────────────────────────────────────────

def _mean(vals):
    v = [x for x in vals if x is not None and not math.isnan(x)]
    return sum(v) / len(v) if v else None

def _median(vals):
    v = sorted(x for x in vals if x is not None and not math.isnan(x))
    if not v:
        return None
    n = len(v)
    return (v[n//2-1] + v[n//2]) / 2 if n % 2 == 0 else v[n//2]

def _sharpe(rets, periods_per_year=52):
    v = [x for x in rets if x is not None and not math.isnan(x)]
    if len(v) < 4:
        return None
    m = sum(v) / len(v)
    s = math.sqrt(sum((x-m)**2 for x in v) / (len(v)-1))
    return (m / 100) / (s / 100) * math.sqrt(periods_per_year) if s > 0 else None

def _hit_rate(rets, threshold_pct):
    v = [x for x in rets if x is not None and not math.isnan(x)]
    if not v:
        return None
    return sum(1 for x in v if x >= threshold_pct) / len(v)


# ── Signal comparison analysis ────────────────────────────────────────────────

def compare_ema_slope_groups(df: pd.DataFrame, forward_days_list: list[int]) -> list[dict]:
    """
    For each forward window, split into slope>0 vs slope<=0 and compare.
    Returns list of result dicts for CSV export.
    """
    results = []

    for fwd in forward_days_list:
        ret_col = f"return_{fwd}d"
        if ret_col not in df.columns:
            continue

        pos  = df[df["flow_ema_slope"] > 0][ret_col].dropna().tolist()
        neg  = df[(df["flow_ema_slope"].isna()) | (df["flow_ema_slope"] <= 0)][ret_col].dropna().tolist()
        all_ = df[ret_col].dropna().tolist()

        pos_mean    = _mean(pos)
        neg_mean    = _mean(neg)
        pos_median  = _median(pos)
        neg_median  = _median(neg)
        pos_sharpe  = _sharpe(pos)
        neg_sharpe  = _sharpe(neg)
        pos_hit     = _hit_rate(pos, _PARABOLIC_THRESHOLD * 100)
        neg_hit     = _hit_rate(neg, _PARABOLIC_THRESHOLD * 100)
        lift        = (pos_hit / neg_hit) if (pos_hit and neg_hit and neg_hit > 0) else None

        log.info("")
        log.info("═" * 62)
        log.info("FLOW EMA SLOPE SIGNAL TEST  |  %d-day forward return", fwd)
        log.info("═" * 62)
        log.info("  Group         n     Mean%%    Median%%   Sharpe   Hit%%")
        log.info("  %-13s %-5d  %+8.1f  %+8.1f   %7s  %6s",
                 "slope > 0", len(pos),
                 pos_mean   or 0, pos_median  or 0,
                 f"{pos_sharpe:.3f}" if pos_sharpe is not None else "n/a",
                 f"{pos_hit*100:.1f}" if pos_hit is not None else "n/a")
        log.info("  %-13s %-5d  %+8.1f  %+8.1f   %7s  %6s",
                 "slope <= 0", len(neg),
                 neg_mean   or 0, neg_median  or 0,
                 f"{neg_sharpe:.3f}" if neg_sharpe is not None else "n/a",
                 f"{neg_hit*100:.1f}" if neg_hit is not None else "n/a")
        log.info("  ─────────────────────────────────────────────────────────")
        log.info("  Mean lift    : %+.1f pp  (slope>0 − slope<=0)",
                 (pos_mean - neg_mean) if pos_mean and neg_mean else 0)
        log.info("  Hit rate lift: %.2fx", lift or 0)

        if pos_mean and neg_mean:
            if pos_mean > neg_mean * 1.2:
                verdict = "SIGNAL CONFIRMED: slope>0 meaningfully outperforms slope<=0"
            elif pos_mean > neg_mean:
                verdict = "WEAK SIGNAL: slope>0 slightly better but not decisive"
            else:
                verdict = "SIGNAL FAILS: slope>0 does NOT outperform slope<=0"
        else:
            verdict = "INSUFFICIENT DATA"
        log.info("  Verdict      : %s", verdict)
        log.info("═" * 62)

        results.append({
            "forward_days": fwd,
            "pos_n": len(pos), "pos_mean": pos_mean, "pos_median": pos_median,
            "pos_sharpe": pos_sharpe, "pos_hit_rate": pos_hit,
            "neg_n": len(neg), "neg_mean": neg_mean, "neg_median": neg_median,
            "neg_sharpe": neg_sharpe, "neg_hit_rate": neg_hit,
            "mean_lift_pp": (pos_mean - neg_mean) if pos_mean and neg_mean else None,
            "hit_lift_x": lift,
            "verdict": verdict,
        })

    return results


# ── VectorBT strategy comparison ─────────────────────────────────────────────

_SIGNAL_MODES = {
    "baseline":       "parabolic>=55, flow>=60  (current strategy)",
    "slope_positive": "parabolic>=55, flow>=60, slope>0",
    "slope_crossing": "parabolic>=55, flow>=60, slope crosses 0→+",
    "no_flow":        "parabolic>=55, NO flow gate  (flow weight=0%)",
    "no_flow_cross":  "parabolic>=55, NO flow gate, slope crosses 0→+",
}


def run_ema_slope_strategy(
    scores: pd.DataFrame,
    prices: pd.DataFrame,
    engine,
) -> None:
    """
    Compare five VectorBT portfolios to find the best signal configuration:
      A) Baseline         : parabolic>=55, flow>=60
      B) Slope-positive   : baseline + slope>0
      C) Slope-crossing   : baseline + slope crosses 0→+ (zero-crossing)
      D) No-flow          : parabolic>=55, no flow_score gate (flow weight=0%)
      E) No-flow-crossing : D + slope crossing
    """
    log.info("\nRunning VectorBT 5-way comparison …")

    sql_reserves = """
        SELECT DISTINCT ON (netuid, day)
            netuid,
            ('2025-02-14'::date + ((block_number - 4920000) / 7200)::int) AS day,
            tao_reserve
        FROM subnet_pool_snapshots
        WHERE netuid != 0 AND tao_reserve IS NOT NULL
        ORDER BY netuid, day, block_number DESC
    """
    res_df = pd.read_sql(sql_reserves, engine)
    res_df["day"] = pd.to_datetime(res_df["day"])
    reserves = res_df.pivot(index="day", columns="netuid", values="tao_reserve").sort_index()
    reserves = reserves.reindex(prices.index, method="ffill")

    # Build a per-(netuid, date) slope lookup for zero-crossing detection.
    # Zero-crossing = slope at current checkpoint > 0 AND slope 7 days prior <= 0.
    ema_pivot = (
        scores[["checkpoint_date", "netuid", "flow_ema_slope"]]
        .dropna(subset=["flow_ema_slope"])
        .drop_duplicates(subset=["checkpoint_date", "netuid"])
        .set_index(["checkpoint_date", "netuid"])["flow_ema_slope"]
    )

    def _is_crossing(cp_date: pd.Timestamp, netuid: int) -> bool:
        """True iff slope at cp_date > 0 and slope 7 days prior was <= 0."""
        try:
            slope_now = ema_pivot.loc[(cp_date, netuid)]
        except KeyError:
            return False
        if pd.isna(slope_now) or slope_now <= 0:
            return False
        prev_date = cp_date - pd.Timedelta(days=7)
        # Find closest prior checkpoint within ±4 days
        candidates = ema_pivot.xs(netuid, level="netuid") if netuid in ema_pivot.index.get_level_values("netuid") else pd.Series(dtype=float)
        window = candidates.loc[
            (candidates.index >= prev_date - pd.Timedelta(days=4)) &
            (candidates.index <= prev_date + pd.Timedelta(days=4)) &
            (candidates.index < cp_date)
        ]
        if window.empty:
            return False
        slope_prev = window.iloc[-1]
        return (not pd.isna(slope_prev)) and float(slope_prev) <= 0

    def _build_signals(mode: str) -> pd.DataFrame:
        entries = pd.DataFrame(False, index=prices.index, columns=prices.columns)
        for cp_date, group in scores.groupby("checkpoint_date"):
            if cp_date not in prices.index:
                continue
            for _, row in group.iterrows():
                nid = row["netuid"]
                if float(row["parabolic_score"] or 0) < 55:
                    continue

                # Flow gate: skip for no_flow / no_flow_cross modes
                if mode in ("baseline", "slope_positive", "slope_crossing"):
                    if float(row["flow_score"] or 0) < 60:
                        continue

                # Slope filter
                if mode == "slope_positive":
                    slope = row.get("flow_ema_slope")
                    if slope is None or pd.isna(slope) or float(slope) <= 0:
                        continue
                elif mode in ("slope_crossing", "no_flow_cross"):
                    if not _is_crossing(cp_date, nid):
                        continue

                if nid not in reserves.columns:
                    continue
                reserve = reserves.loc[cp_date, nid] if cp_date in reserves.index else None
                if reserve is None or pd.isna(reserve) or reserve >= 50_000:
                    continue
                price_now = prices.loc[cp_date, nid] if nid in prices.columns else None
                if price_now is None or pd.isna(price_now) or price_now <= 0:
                    continue
                d_30ago = cp_date - pd.Timedelta(days=30)
                hist = prices[nid].dropna().loc[:d_30ago]
                if hist.empty or hist.iloc[-1] <= 0:
                    continue
                if (price_now - hist.iloc[-1]) / hist.iloc[-1] * 100 > 5.0:
                    continue
                entries.loc[cp_date, nid] = True
        return entries

    def _run_vbt(entries, label: str):
        close = prices.ffill()
        pf = vbt.Portfolio.from_signals(
            close=close, entries=entries,
            exits=pd.DataFrame(False, index=close.index, columns=close.columns),
            sl_stop=TRAIL_STOP_PCT, sl_trail=True,
            init_cash=10_000, size=1.0, size_type="value",
            fees=0.001, freq="1D", call_seq="auto",
        )
        tr = pf.trades.records_readable
        n  = len(tr)
        if n == 0:
            log.info("  [%s]  No trades.", label)
            return
        wins = int((tr["PnL"] > 0).sum())
        gross_p = tr[tr["PnL"] > 0]["PnL"].sum()
        gross_l = abs(tr[tr["PnL"] < 0]["PnL"].sum())
        pf_ratio = gross_p / gross_l if gross_l > 0 else float("inf")
        total_pnl = tr["PnL"].sum()
        rets = tr["Return"].dropna().values
        m, s = rets.mean(), rets.std(ddof=1)
        sharpe = (m / s) * math.sqrt(52) if s > 0 else None
        neg = rets[rets < 0]
        sd_neg = neg.std(ddof=1) if len(neg) > 1 else 0
        sortino = (m / sd_neg) * math.sqrt(52) if sd_neg > 0 else None
        log.info("")
        log.info("  ── %s", label)
        log.info("     Trades: %d  |  Win rate: %.1f%%  |  P&L: %+.2f TAO",
                 n, wins / n * 100, total_pnl)
        log.info("     Sharpe: %s  |  Sortino: %s  |  Profit Factor: %.3f",
                 f"{sharpe:.3f}" if sharpe is not None else "n/a",
                 f"{sortino:.3f}" if sortino is not None else "n/a",
                 pf_ratio)

    log.info("\n" + "═" * 62)
    log.info("5-WAY VectorBT SIGNAL COMPARISON  (Trail-25 exit)")
    log.info("═" * 62)
    for mode, desc in _SIGNAL_MODES.items():
        sig = _build_signals(mode)
        n_sig = int(sig.sum().sum())
        log.info("\n  Mode: %s  [signals=%d]", mode, n_sig)
        _run_vbt(sig, desc)
    log.info("\n" + "═" * 62)


# ── CSV export ────────────────────────────────────────────────────────────────

def save_results(df: pd.DataFrame, stats: list[dict], output_dir: Path) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)

    # Full per-row data with ema slope and returns
    row_path = output_dir / "ema_signal_rows.csv"
    cols = ["checkpoint_date", "netuid", "parabolic_score", "flow_score",
            "flow_ema_30d", "flow_ema_slope"] + \
           [c for c in df.columns if c.startswith("return_")]
    df[cols].to_csv(row_path, index=False)
    log.info("Per-row results saved to %s", row_path)

    # Summary stats
    if stats:
        stat_path = output_dir / "ema_signal_stats.csv"
        with open(stat_path, "w", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=list(stats[0].keys()))
            writer.writeheader()
            writer.writerows(stats)
        log.info("Summary stats saved to %s", stat_path)


# ── Main ──────────────────────────────────────────────────────────────────────

def run(
    db_host: str = "localhost",
    db_port: int = 5432,
    db_user: str = "tao",
    db_pass: str = "",
    db_name: str = "tao_fund",
    forward_days_list: list[int] = None,
    run_vbt: bool = True,
    output_csv: bool = True,
    output_dir: Path = OUTPUT_DIR,
) -> None:
    if forward_days_list is None:
        forward_days_list = [7, 30, 60]

    engine = _make_engine(db_host, db_port, db_user, db_pass, db_name)

    log.info("=== FLOW EMA SLOPE SIGNAL TEST ===")
    scores = load_scores_with_ema(engine)
    prices = load_daily_prices(engine)

    # Recompute EMA from raw pool data (historical backtest lacks EMA in subnet_scores)
    ema_df = compute_ema_slopes_from_pool(engine, prices)

    # Merge EMA slope onto scores by (checkpoint_date, netuid)
    ema_lookup = ema_df.rename(columns={"day": "checkpoint_date", "slope": "flow_ema_slope", "ema": "flow_ema_30d"})
    scores = scores.merge(ema_lookup[["checkpoint_date", "netuid", "flow_ema_30d", "flow_ema_slope"]],
                          on=["checkpoint_date", "netuid"], how="left")

    ema_coverage = scores["flow_ema_slope"].notna().sum()
    log.info("flow_ema_slope coverage after recompute: %d / %d rows (%.1f%%)",
             ema_coverage, len(scores), ema_coverage / len(scores) * 100)

    # Attach forward returns
    scores = attach_forward_returns(scores, prices, forward_days_list)

    # Statistical comparison
    stats = compare_ema_slope_groups(scores, forward_days_list)

    # VectorBT strategy comparison (baseline vs EMA-gated)
    if run_vbt:
        run_ema_slope_strategy(scores, prices, engine)

    if output_csv:
        save_results(scores, stats, output_dir)


def main() -> None:
    parser = argparse.ArgumentParser(description="Flow EMA slope signal test")
    parser.add_argument("--db-host",      default="localhost")
    parser.add_argument("--db-port",      type=int, default=5432)
    parser.add_argument("--db-user",      default="tao")
    parser.add_argument("--db-name",      default="tao_fund")
    parser.add_argument("--forward-days", type=int, action="append", dest="forward_days")
    parser.add_argument("--no-vbt",       action="store_true")
    parser.add_argument("--no-csv",       action="store_true")
    parser.add_argument("--output-dir",   default="data/backtest")
    args = parser.parse_args()

    import os
    db_pass = os.environ.get("POSTGRES_PASSWORD", "")
    fwd = args.forward_days or [7, 30, 60]

    run(
        db_host=args.db_host,
        db_port=args.db_port,
        db_user=args.db_user,
        db_pass=db_pass,
        db_name=args.db_name,
        forward_days_list=fwd,
        run_vbt=not args.no_vbt,
        output_csv=not args.no_csv,
        output_dir=Path(args.output_dir),
    )


if __name__ == "__main__":
    main()
