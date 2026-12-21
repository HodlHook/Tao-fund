"""
Empirical Lag Test — Step 3 of the Validation Sprint.

Tests the claim: "Flow peak → emission peak ~30 days later → price peak."

Method:
  For each subnet with sufficient data:
    1. Compute daily flow (tao_reserve delta)
    2. Cross-correlate flow vs emission_tao_per_day at lags 0–60 days
    3. Cross-correlate flow vs alpha_price_tao at lags 0–60 days
    4. Find the lag with maximum correlation (= empirically optimal lag)

Then:
  - Plot per-subnet 4-line charts: flow / EMA / emissions / price with peaks marked
  - Print aggregate distribution of optimal lags
  - Save all charts to data/charts/lag_analysis/

Usage:
  python -m src.backtest.lag_analysis
  python -m src.backtest.lag_analysis --subnet 7 --subnet 56 --subnet 62
  python -m src.backtest.lag_analysis --top-n 10  (top 10 subnets by backtest P&L)
  python -m src.backtest.lag_analysis --max-lag 60 --db-host localhost
"""

from __future__ import annotations

import argparse
import logging
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import matplotlib
matplotlib.use("Agg")   # no display needed
import matplotlib.pyplot as plt
import matplotlib.dates as mdates
from sqlalchemy import create_engine

log = logging.getLogger(__name__)
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
    stream=sys.stdout,
)

_DTAO_LAUNCH_DATE  = "2025-02-14"
_DTAO_LAUNCH_BLOCK = 4_920_000
_BLOCKS_PER_DAY    = 7_200
_EMA_HALF_LIFE     = 30
_EMA_ALPHA         = 1.0 - math.exp(-math.log(2) / _EMA_HALF_LIFE)

OUTPUT_DIR = Path("data/charts/lag_analysis")


def _make_engine(host, port, user, password, dbname):
    return create_engine(
        f"postgresql://{user}:{password}@{host}:{port}/{dbname}",
        pool_pre_ping=True,
    )


# ── Data loading ──────────────────────────────────────────────────────────────

def load_pool_data(engine) -> pd.DataFrame:
    """Daily tao_reserve + alpha_price_tao per subnet."""
    sql = """
        SELECT DISTINCT ON (netuid, day)
            netuid,
            ('2025-02-14'::date + ((block_number - 4920000) / 7200)::int) AS day,
            tao_reserve,
            alpha_price_tao
        FROM subnet_pool_snapshots
        WHERE netuid != 0
          AND tao_reserve IS NOT NULL AND tao_reserve > 0
          AND alpha_price_tao IS NOT NULL AND alpha_price_tao > 0
        ORDER BY netuid, day, block_number DESC
    """
    df = pd.read_sql(sql, engine)
    df["day"] = pd.to_datetime(df["day"])
    return df


def load_emission_data(engine) -> pd.DataFrame:
    """
    Daily emission proxy per subnet.

    NOTE: subnet_emission_snapshots.emission_tao_per_day is constant at 20 TAO
    for all subnets in our DB — zero variance, cannot be correlated.

    In Bittensor dTAO, actual subnet emissions ∝ tao_reserve / sum(all tao_reserves).
    We therefore use tao_reserve as the emission proxy: it's directly proportional
    to the real emission share, and it does vary over time.
    This column is renamed to 'emission_proxy' to be explicit.
    """
    sql = """
        SELECT DISTINCT ON (netuid, day)
            netuid,
            ('2025-02-14'::date + ((block_number - 4920000) / 7200)::int) AS day,
            tao_reserve AS emission_proxy
        FROM subnet_pool_snapshots
        WHERE netuid != 0 AND tao_reserve IS NOT NULL AND tao_reserve > 0
        ORDER BY netuid, day, block_number DESC
    """
    df = pd.read_sql(sql, engine)
    df["day"] = pd.to_datetime(df["day"])
    return df


def load_subnet_names(engine) -> dict[int, str]:
    df = pd.read_sql("SELECT netuid, name FROM subnets", engine)
    return {r.netuid: r.name or f"subnet-{r.netuid}" for r in df.itertuples()}


def load_top_subnets_by_pnl(engine, top_n: int = 10) -> list[int]:
    """Return netuids that appeared most often in the top of the scoring leaderboard."""
    sql = f"""
        SELECT netuid, COUNT(*) as appearances, AVG(parabolic_score) as avg_score
        FROM subnet_scores
        WHERE netuid != 0 AND parabolic_score >= 55
        GROUP BY netuid
        ORDER BY appearances DESC, avg_score DESC
        LIMIT {top_n}
    """
    df = pd.read_sql(sql, engine)
    return df["netuid"].tolist()


# ── EMA computation ───────────────────────────────────────────────────────────

def compute_ema(flow_series: pd.Series) -> pd.Series:
    """30-day half-life EMA of daily flow values."""
    ema = pd.Series(index=flow_series.index, dtype=float)
    if flow_series.empty:
        return ema
    prev = float(flow_series.iloc[0])
    for i, (idx, val) in enumerate(flow_series.items()):
        prev = _EMA_ALPHA * float(val) + (1 - _EMA_ALPHA) * prev
        ema[idx] = prev
    return ema


# ── Cross-correlation ─────────────────────────────────────────────────────────

def cross_corr_at_lag(x: pd.Series, y: pd.Series, lag: int) -> float | None:
    """
    Pearson correlation of x[t] vs y[t+lag].
    Positive lag = y follows x by `lag` days (y responds to x later).
    """
    x_arr = x.values[:-lag] if lag > 0 else x.values
    y_arr = y.values[lag:]  if lag > 0 else y.values

    if len(x_arr) < 10 or len(y_arr) < 10:
        return None

    # Align lengths
    n = min(len(x_arr), len(y_arr))
    x_arr, y_arr = x_arr[:n], y_arr[:n]

    # Remove NaNs
    mask = ~(np.isnan(x_arr) | np.isnan(y_arr))
    if mask.sum() < 10:
        return None

    xa, ya = x_arr[mask], y_arr[mask]
    if xa.std() == 0 or ya.std() == 0:
        return None
    return float(np.corrcoef(xa, ya)[0, 1])


def find_optimal_lag(
    flow: pd.Series,
    target: pd.Series,
    max_lag: int = 60,
) -> dict:
    """
    Find the lag (0–max_lag days) where cross-correlation between flow and target is highest.
    Returns: {optimal_lag, max_corr, corr_at_0, corr_profile (list)}
    """
    corr_profile = []
    for lag in range(0, max_lag + 1):
        c = cross_corr_at_lag(flow, target, lag)
        corr_profile.append(c if c is not None else float("nan"))

    valid = [(i, c) for i, c in enumerate(corr_profile) if not math.isnan(c)]
    if not valid:
        return {"optimal_lag": None, "max_corr": None, "corr_at_0": None, "corr_profile": corr_profile}

    opt_lag, max_corr = max(valid, key=lambda x: x[1])
    corr_at_0 = corr_profile[0] if not math.isnan(corr_profile[0]) else None

    return {
        "optimal_lag": opt_lag,
        "max_corr": max_corr,
        "corr_at_0": corr_at_0,
        "corr_profile": corr_profile,
    }


# ── Peak detection ────────────────────────────────────────────────────────────

def find_peaks_simple(series: pd.Series, min_prominence: float = 0.1) -> pd.DatetimeIndex:
    """
    Find local maxima in a series.
    A point is a peak if it's >= all neighbours within a 14-day window
    and >= (global_max * min_prominence).
    """
    vals = series.dropna()
    if vals.empty:
        return pd.DatetimeIndex([])

    threshold = vals.max() * min_prominence
    peaks = []
    arr   = vals.values
    dates = vals.index

    for i in range(14, len(arr) - 14):
        window = arr[max(0, i-14):i+15]
        if arr[i] == window.max() and arr[i] >= threshold:
            peaks.append(dates[i])

    return pd.DatetimeIndex(peaks)


# ── 4-line chart ──────────────────────────────────────────────────────────────

def plot_subnet_chart(
    netuid: int,
    name: str,
    flow: pd.Series,
    ema: pd.Series,
    emissions: pd.Series,
    price: pd.Series,
    lag_flow_emission: dict,
    lag_flow_price: dict,
    output_dir: Path,
) -> None:
    """
    4-panel chart:
      Panel 1: daily TAO flow (raw delta) + EMA
      Panel 2: emission_tao_per_day
      Panel 3: alpha_price_tao
      Panel 4: cross-correlation profile (flow → emission, flow → price)
    Peaks marked with vertical dashed lines.
    """
    fig, axes = plt.subplots(4, 1, figsize=(14, 16), sharex=False)
    def _fmt_lag(lag_dict, label):
        ol = lag_dict.get("optimal_lag")
        mc = lag_dict.get("max_corr")
        if ol is None:
            return f"{label}: no data"
        return f"{label}: opt lag={ol}d  r={mc:.3f}"

    fig.suptitle(
        f"Subnet {netuid}: {name}\n"
        + _fmt_lag(lag_flow_emission, "Flow→Reserve(proxy)") + "  |  "
        + _fmt_lag(lag_flow_price, "Flow→Price"),
        fontsize=12, y=0.98
    )

    colors = {"flow": "#4a90d9", "ema": "#e67e22", "emission": "#2ecc71", "price": "#e74c3c"}

    # ── Panel 1: Flow + EMA ────────────────────────────────────────────────────
    ax1 = axes[0]
    ax1.bar(flow.index, flow.values, color=colors["flow"], alpha=0.4, width=1, label="Daily flow (TAO)")
    ax1b = ax1.twinx()
    ax1b.plot(ema.index, ema.values, color=colors["ema"], linewidth=2, label="Flow EMA-30d")
    ax1.set_ylabel("Daily TAO flow", fontsize=9)
    ax1b.set_ylabel("EMA (TAO/day)", fontsize=9)
    ax1.set_title("1. TAO Flow + 30d EMA", fontsize=10)
    lines1  = ax1.get_legend_handles_labels()
    lines1b = ax1b.get_legend_handles_labels()
    ax1.legend(lines1[0] + lines1b[0], lines1[1] + lines1b[1], loc="upper left", fontsize=8)

    # Mark EMA peaks
    ema_peaks = find_peaks_simple(ema)
    for pk in ema_peaks:
        ax1.axvline(pk, color=colors["ema"], alpha=0.5, linewidth=1, linestyle="--")

    # ── Panel 2: Emissions ─────────────────────────────────────────────────────
    ax2 = axes[1]
    ax2.plot(emissions.index, emissions.values, color=colors["emission"], linewidth=1.5)
    ax2.fill_between(emissions.index, emissions.values, alpha=0.2, color=colors["emission"])
    ax2.set_ylabel("TAO Reserve (emission proxy)", fontsize=9)
    ax2.set_title("2. TAO Reserve (∝ emission share in dTAO)", fontsize=10)

    em_peaks = find_peaks_simple(emissions)
    for pk in em_peaks:
        ax2.axvline(pk, color=colors["emission"], alpha=0.6, linewidth=1.2, linestyle="--")
    # Also show EMA peaks (shifted by optimal lag) for comparison
    opt_lag_em = lag_flow_emission.get("optimal_lag") or 0
    for pk in ema_peaks:
        shifted = pk + pd.Timedelta(days=opt_lag_em)
        ax2.axvline(shifted, color=colors["ema"], alpha=0.3, linewidth=1, linestyle=":")

    # ── Panel 3: Price ─────────────────────────────────────────────────────────
    ax3 = axes[2]
    ax3.plot(price.index, price.values, color=colors["price"], linewidth=1.5)
    ax3.set_ylabel("Alpha Price (TAO)", fontsize=9)
    ax3.set_title("3. Alpha Price", fontsize=10)
    ax3.set_yscale("log")

    price_peaks = find_peaks_simple(price)
    for pk in price_peaks:
        ax3.axvline(pk, color=colors["price"], alpha=0.6, linewidth=1.2, linestyle="--")
    opt_lag_pr = lag_flow_price.get("optimal_lag") or 0
    for pk in ema_peaks:
        shifted = pk + pd.Timedelta(days=opt_lag_pr)
        ax3.axvline(shifted, color=colors["ema"], alpha=0.3, linewidth=1, linestyle=":")

    # ── Panel 4: Correlation profiles ─────────────────────────────────────────
    ax4 = axes[3]
    lags = list(range(len(lag_flow_emission["corr_profile"])))
    corr_em = [c if not math.isnan(c) else None for c in lag_flow_emission["corr_profile"]]
    corr_pr = [c if not math.isnan(c) else None for c in lag_flow_price["corr_profile"]]

    em_valid = [(l, c) for l, c in zip(lags, corr_em) if c is not None]
    pr_valid = [(l, c) for l, c in zip(lags, corr_pr) if c is not None]

    if em_valid:
        ax4.plot([x[0] for x in em_valid], [x[1] for x in em_valid],
                 color=colors["emission"], label="Flow → Emission", linewidth=2)
    if pr_valid:
        ax4.plot([x[0] for x in pr_valid], [x[1] for x in pr_valid],
                 color=colors["price"], label="Flow → Price", linewidth=2)

    ax4.axhline(0, color="gray", linewidth=0.8, alpha=0.5)
    ax4.axvline(30, color="black", linewidth=1, linestyle="--", alpha=0.4, label="30d (current assumption)")
    if lag_flow_emission["optimal_lag"] is not None:
        ax4.axvline(lag_flow_emission["optimal_lag"], color=colors["emission"],
                    linewidth=1.5, linestyle=":", alpha=0.7,
                    label=f"Emission opt. lag={lag_flow_emission['optimal_lag']}d")
    if lag_flow_price["optimal_lag"] is not None:
        ax4.axvline(lag_flow_price["optimal_lag"], color=colors["price"],
                    linewidth=1.5, linestyle=":", alpha=0.7,
                    label=f"Price opt. lag={lag_flow_price['optimal_lag']}d")

    ax4.set_xlabel("Lag (days)", fontsize=9)
    ax4.set_ylabel("Pearson r", fontsize=9)
    ax4.set_title("4. Cross-correlation: Flow vs Emission / Price at each lag", fontsize=10)
    ax4.legend(fontsize=8, loc="upper right")
    ax4.set_xlim(0, len(lags) - 1)

    # Format dates on panels 1-3
    for ax in [ax1, ax2, ax3]:
        ax.xaxis.set_major_formatter(mdates.DateFormatter("%b %Y"))
        ax.xaxis.set_major_locator(mdates.MonthLocator(interval=2))
        plt.setp(ax.xaxis.get_majorticklabels(), rotation=30, fontsize=8)

    plt.tight_layout(rect=[0, 0, 1, 0.96])
    output_dir.mkdir(parents=True, exist_ok=True)
    path = output_dir / f"netuid_{netuid:03d}_{name[:20].replace(' ', '_')}.png"
    plt.savefig(path, dpi=130, bbox_inches="tight")
    plt.close()
    log.info("  Chart saved: %s", path)


# ── Main analysis ─────────────────────────────────────────────────────────────

def analyse(
    engine,
    netuids: list[int],
    names: dict[int, str],
    pool_df: pd.DataFrame,
    emission_df: pd.DataFrame,
    max_lag: int,
    output_dir: Path,
) -> list[dict]:
    results = []

    for netuid in netuids:
        name = names.get(netuid, f"subnet-{netuid}")
        log.info("Analysing netuid %d (%s) …", netuid, name)

        pool   = pool_df[pool_df["netuid"] == netuid].set_index("day").sort_index()
        emiss  = emission_df[emission_df["netuid"] == netuid].set_index("day").sort_index()
        # emission_proxy = tao_reserve (proportional to actual dTAO emissions)

        if pool.empty:
            log.warning("  No pool data — skipping")
            continue

        reserve = pool["tao_reserve"].dropna()
        price   = pool["alpha_price_tao"].dropna()

        if len(reserve) < 30:
            log.warning("  Insufficient reserve data (%d days) — skipping", len(reserve))
            continue

        # Daily flow = daily change in tao_reserve
        flow = reserve.diff().dropna()

        # EMA of flow
        ema = compute_ema(flow)

        # Emissions
        emission = emiss["emission_proxy"].dropna() if not emiss.empty else pd.Series(dtype=float)

        # Align all series to a common date range
        common_idx = flow.index
        if not emission.empty:
            common_idx = common_idx.intersection(emission.index.union(flow.index))

        # Cross-correlations
        if not emission.empty and len(emission) >= 30:
            lag_em = find_optimal_lag(flow, emission, max_lag)
        else:
            lag_em = {"optimal_lag": None, "max_corr": None, "corr_at_0": None, "corr_profile": []}

        if len(price) >= 30:
            # Align price to flow index
            price_aligned = price.reindex(flow.index, method="nearest", tolerance=pd.Timedelta("2D"))
            lag_pr = find_optimal_lag(flow, price_aligned, max_lag)
        else:
            lag_pr = {"optimal_lag": None, "max_corr": None, "corr_at_0": None, "corr_profile": []}

        log.info(
            "  Flow→Emission: opt_lag=%s  r=%.3f  |  Flow→Price: opt_lag=%s  r=%.3f",
            lag_em["optimal_lag"], lag_em["max_corr"] or 0,
            lag_pr["optimal_lag"], lag_pr["max_corr"] or 0,
        )

        # Check whether 30d is actually near the optimal
        def _lag_vs_30(lag_dict):
            ol = lag_dict.get("optimal_lag")
            if ol is None:
                return "no data"
            diff = abs(ol - 30)
            if diff <= 5:
                return f"CONFIRMED (~30d, actual={ol}d)"
            elif ol < 30:
                return f"SHORTER than 30d (actual={ol}d)"
            else:
                return f"LONGER than 30d (actual={ol}d)"

        log.info("  30d assumption check:")
        log.info("    Flow→Emission: %s", _lag_vs_30(lag_em))
        log.info("    Flow→Price:    %s", _lag_vs_30(lag_pr))

        # Generate chart
        try:
            plot_subnet_chart(
                netuid=netuid, name=name,
                flow=flow, ema=ema,
                emissions=emission if not emission.empty else pd.Series(dtype=float),
                price=price,
                lag_flow_emission=lag_em,
                lag_flow_price=lag_pr,
                output_dir=output_dir,
            )
        except Exception as exc:
            log.warning("  Chart failed for netuid %d: %s", netuid, exc)

        results.append({
            "netuid": netuid,
            "name": name,
            "n_days": len(flow),
            "flow_emission_opt_lag": lag_em["optimal_lag"],
            "flow_emission_max_corr": lag_em["max_corr"],
            "flow_price_opt_lag": lag_pr["optimal_lag"],
            "flow_price_max_corr": lag_pr["max_corr"],
            "emission_lag_vs_30d": _lag_vs_30(lag_em),
            "price_lag_vs_30d": _lag_vs_30(lag_pr),
        })

    return results


def print_summary(results: list[dict]) -> None:
    if not results:
        return

    em_lags = [r["flow_emission_opt_lag"] for r in results if r["flow_emission_opt_lag"] is not None]
    pr_lags = [r["flow_price_opt_lag"]    for r in results if r["flow_price_opt_lag"]    is not None]

    log.info("")
    log.info("=" * 62)
    log.info("LAG ANALYSIS SUMMARY (%d subnets)", len(results))
    log.info("=" * 62)
    log.info("  %-6s  %-22s  %8s  %8s  %8s  %8s",
             "Netuid", "Name", "Em lag", "Em r", "Pr lag", "Pr r")
    log.info("  " + "─" * 58)
    for r in sorted(results, key=lambda x: x["netuid"]):
        log.info("  %-6d  %-22s  %8s  %8s  %8s  %8s",
                 r["netuid"], r["name"][:22],
                 f"{r['flow_emission_opt_lag']}d"   if r["flow_emission_opt_lag"]  is not None else "n/a",
                 f"{r['flow_emission_max_corr']:.3f}" if r["flow_emission_max_corr"] is not None else "n/a",
                 f"{r['flow_price_opt_lag']}d"       if r["flow_price_opt_lag"]     is not None else "n/a",
                 f"{r['flow_price_max_corr']:.3f}"   if r["flow_price_max_corr"]    is not None else "n/a",
                 )

    log.info("  " + "─" * 58)
    if em_lags:
        log.info("  Flow→Emission lag: median=%dd  mean=%.1fd  range=%d–%dd",
                 int(np.median(em_lags)), np.mean(em_lags), min(em_lags), max(em_lags))
    if pr_lags:
        log.info("  Flow→Price lag:    median=%dd  mean=%.1fd  range=%d–%dd",
                 int(np.median(pr_lags)), np.mean(pr_lags), min(pr_lags), max(pr_lags))

    # Count how many have lag close to 30d
    em_near30 = sum(1 for l in em_lags if abs(l - 30) <= 7)
    pr_near30 = sum(1 for l in pr_lags if abs(l - 30) <= 7)
    log.info("")
    log.info("  Subnets with optimal lag within 7d of 30d assumption:")
    log.info("    Flow→Emission: %d / %d (%.0f%%)",
             em_near30, len(em_lags), em_near30/len(em_lags)*100 if em_lags else 0)
    log.info("    Flow→Price:    %d / %d (%.0f%%)",
             pr_near30, len(pr_lags), pr_near30/len(pr_lags)*100 if pr_lags else 0)
    log.info("=" * 62)


# ── Main ──────────────────────────────────────────────────────────────────────

def run(
    db_host: str    = "localhost",
    db_port: int    = 5432,
    db_user: str    = "tao",
    db_pass: str    = "",
    db_name: str    = "tao_fund",
    netuids: list[int] = None,
    top_n: int      = 10,
    max_lag: int    = 60,
    output_dir: Path = OUTPUT_DIR,
    output_csv: bool = True,
) -> None:
    engine = _make_engine(db_host, db_port, db_user, db_pass, db_name)
    names  = load_subnet_names(engine)

    if not netuids:
        netuids = load_top_subnets_by_pnl(engine, top_n=top_n)
        log.info("Analysing top %d subnets by scoring frequency: %s", top_n, netuids)

    log.info("Loading raw data …")
    pool_df     = load_pool_data(engine)
    emission_df = load_emission_data(engine)
    log.info("  Pool rows: %d  |  Emission rows: %d", len(pool_df), len(emission_df))

    results = analyse(engine, netuids, names, pool_df, emission_df, max_lag, output_dir)
    print_summary(results)

    if output_csv and results:
        import csv
        output_dir.mkdir(parents=True, exist_ok=True)
        path = output_dir / "lag_analysis_summary.csv"
        with open(path, "w", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=list(results[0].keys()))
            writer.writeheader()
            writer.writerows(results)
        log.info("Summary saved to %s", path)


def main() -> None:
    parser = argparse.ArgumentParser(description="Empirical lag test: flow → emission → price")
    parser.add_argument("--db-host",   default="localhost")
    parser.add_argument("--db-port",   type=int, default=5432)
    parser.add_argument("--db-user",   default="tao")
    parser.add_argument("--db-name",   default="tao_fund")
    parser.add_argument("--subnet",    type=int, action="append", dest="subnets")
    parser.add_argument("--top-n",     type=int, default=10)
    parser.add_argument("--max-lag",   type=int, default=60)
    parser.add_argument("--no-csv",    action="store_true")
    parser.add_argument("--output-dir", default="data/charts/lag_analysis")
    args = parser.parse_args()

    import os
    db_pass = os.environ.get("POSTGRES_PASSWORD", "")

    run(
        db_host=args.db_host,
        db_port=args.db_port,
        db_user=args.db_user,
        db_pass=db_pass,
        db_name=args.db_name,
        netuids=args.subnets or [],
        top_n=args.top_n,
        max_lag=args.max_lag,
        output_dir=Path(args.output_dir),
        output_csv=not args.no_csv,
    )


if __name__ == "__main__":
    main()
