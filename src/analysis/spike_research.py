"""
Spike analysis: reverse-engineer what signals preceded 10x-100x+ moves.

Approach:
  1. Build daily price + tao_reserve matrix for all subnets
  2. Compute rolling 90-day forward max return for each (subnet, day)
  3. Find "setup days" — the day before the spike window opens
  4. Compare setup-day features between spike vs. no-spike groups
  5. Build a simple logistic model to find discriminating signals

Usage:
    python -m src.analysis.spike_research
    python -m src.analysis.spike_research --threshold 10  (default 10x)
    python -m src.analysis.spike_research --output data/analysis/spike_report.txt
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from sqlalchemy import create_engine, text

_DTAO_LAUNCH_DATE  = "2025-02-14"
_DTAO_LAUNCH_BLOCK = 4_920_000

CRASH_START = pd.Timestamp("2026-04-03")
CRASH_END   = pd.Timestamp("2026-04-08")


def load_pool_data(engine) -> pd.DataFrame:
    """Daily price + pool for all non-root subnets."""
    df = pd.read_sql(text("""
        SELECT DISTINCT ON (netuid, block_day)
            netuid,
            ('2025-02-14'::date + ((block_number-4920000)/7200)::int) AS block_day,
            alpha_price_tao,
            tao_reserve
        FROM subnet_pool_snapshots
        WHERE netuid != 0 AND alpha_price_tao > 0 AND tao_reserve > 1
        ORDER BY netuid, block_day, block_number DESC
    """), engine)
    df["block_day"] = pd.to_datetime(df["block_day"])
    return df


def build_features(df: pd.DataFrame, forward_days: int = 90) -> pd.DataFrame:
    """
    For each (netuid, day), compute:
      - forward_mult: max(price[t+1..t+90]) / price[t]
      - features: pool_tao, price, pool_growth_7d, pool_growth_30d,
                  price_change_7d, price_change_30d, days_since_launch,
                  pool_zscore (how unusual pool growth is vs. subnet's own history)
    """
    records = []

    # Remove crash window from forward-return calculation
    df_clean = df[~df["block_day"].between(CRASH_START, CRASH_END)].copy()

    for netuid, grp in df.groupby("netuid"):
        grp = grp.sort_values("block_day").reset_index(drop=True)
        if len(grp) < 40:
            continue

        prices   = grp.set_index("block_day")["alpha_price_tao"]
        reserves = grp.set_index("block_day")["tao_reserve"]
        first_day = grp["block_day"].iloc[0]

        # Only use clean data for forward max
        grp_clean = grp[~grp["block_day"].between(CRASH_START, CRASH_END)]

        for i, row in grp.iterrows():
            t = row["block_day"]
            if t > pd.Timestamp("2026-03-01"):
                break  # need forward runway

            p0 = float(row["alpha_price_tao"])
            r0 = float(row["tao_reserve"])
            if p0 <= 0 or r0 <= 0:
                continue

            # Forward max (next 90 days, excluding crash)
            fwd = grp_clean[
                (grp_clean["block_day"] > t) &
                (grp_clean["block_day"] <= t + pd.Timedelta(days=forward_days))
            ]["alpha_price_tao"]
            if len(fwd) < 5:
                continue
            forward_mult = float(fwd.max()) / p0

            # Lookback features
            def _lookback_price(days):
                past = prices[
                    (prices.index >= t - pd.Timedelta(days=days + 3)) &
                    (prices.index <= t - pd.Timedelta(days=days - 3))
                ]
                return float(past.iloc[-1]) if len(past) > 0 else None

            def _lookback_reserve(days):
                past = reserves[
                    (reserves.index >= t - pd.Timedelta(days=days + 3)) &
                    (reserves.index <= t - pd.Timedelta(days=days - 3))
                ]
                return float(past.iloc[-1]) if len(past) > 0 else None

            p7   = _lookback_price(7)
            p30  = _lookback_price(30)
            r7   = _lookback_reserve(7)
            r30  = _lookback_reserve(30)

            price_chg_7d  = (p0 - p7)  / p7  * 100 if p7  and p7 > 0 else None
            price_chg_30d = (p0 - p30) / p30 * 100 if p30 and p30 > 0 else None
            pool_chg_7d   = (r0 - r7)  / r7  * 100 if r7  and r7 > 0 else None
            pool_chg_30d  = (r0 - r30) / r30 * 100 if r30 and r30 > 0 else None

            # Pool growth acceleration: 7d growth vs. 30d growth
            pool_accel = (pool_chg_7d or 0) - (pool_chg_30d or 0) / 4 if pool_chg_30d else None

            # Price level bucket (floor vs. mid vs. elevated)
            if p0 < 0.002:    price_level = "floor"
            elif p0 < 0.01:   price_level = "low"
            elif p0 < 0.1:    price_level = "mid"
            else:             price_level = "high"

            records.append({
                "netuid":        netuid,
                "date":          t,
                "forward_mult":  forward_mult,
                "price":         p0,
                "pool_tao":      r0,
                "price_chg_7d":  price_chg_7d,
                "price_chg_30d": price_chg_30d,
                "pool_chg_7d":   pool_chg_7d,
                "pool_chg_30d":  pool_chg_30d,
                "pool_accel":    pool_accel,
                "days_alive":    (t - first_day).days,
                "price_level":   price_level,
            })

    return pd.DataFrame(records)


def analyse(features: pd.DataFrame, threshold: float = 10.0, out=None):
    """Print comparison of pre-spike vs. no-spike conditions."""

    def p(s):
        print(s)
        if out:
            out.write(s + "\n")

    # Only use floor/low price subnets (where big moves are possible)
    fl = features[features["price"] < 0.01].copy()

    spike    = fl[fl["forward_mult"] >= threshold]
    no_spike = fl[fl["forward_mult"] < threshold]

    p(f"\n{'='*70}")
    p(f"SPIKE ANALYSIS  (threshold: {threshold}x, forward window: 90 days)")
    p(f"{'='*70}")
    p(f"Total setup days analysed (price < 0.01 TAO): {len(fl):,}")
    p(f"  Spike days   (≥{threshold}x forward): {len(spike):,}  ({len(spike)/len(fl)*100:.1f}%)")
    p(f"  No-spike days (<{threshold}x forward): {len(no_spike):,}")
    p(f"  Unique subnets that spiked: {spike['netuid'].nunique()}")
    p("")

    cols = ["price", "pool_tao", "price_chg_7d", "price_chg_30d",
            "pool_chg_7d", "pool_chg_30d", "pool_accel"]
    col_labels = {
        "price":         "Price (TAO)",
        "pool_tao":      "Pool size (TAO)",
        "price_chg_7d":  "Price chg 7d (%)",
        "price_chg_30d": "Price chg 30d (%)",
        "pool_chg_7d":   "Pool chg 7d (%)",
        "pool_chg_30d":  "Pool chg 30d (%)",
        "pool_accel":    "Pool acceleration (7d vs 30d/4)",
    }

    p(f"{'Feature':<30} {'No-spike median':>16} {'Spike median':>14} {'Ratio':>8}")
    p("-" * 72)
    for col in cols:
        ns_med = no_spike[col].dropna().median()
        sp_med = spike[col].dropna().median()
        ratio  = sp_med / ns_med if ns_med and ns_med != 0 else float("nan")
        p(f"{col_labels[col]:<30} {ns_med:>16.4f} {sp_med:>14.4f} {ratio:>8.2f}x")

    p("")
    p("── Pool growth distribution for spike vs. no-spike ─────────────────────")
    for pct in [25, 50, 75, 90, 95]:
        sp_pct  = spike["pool_chg_7d"].dropna().quantile(pct/100)
        ns_pct  = no_spike["pool_chg_7d"].dropna().quantile(pct/100)
        sp30    = spike["pool_chg_30d"].dropna().quantile(pct/100)
        ns30    = no_spike["pool_chg_30d"].dropna().quantile(pct/100)
        p(f"  p{pct:>2}: pool_chg_7d  spike={sp_pct:>+7.1f}%  no-spike={ns_pct:>+7.1f}%   "
          f"pool_chg_30d spike={sp30:>+7.1f}%  no-spike={ns30:>+7.1f}%")

    p("")
    p("── Price level distribution for spike subnets ──────────────────────────")
    for lv, cnt in spike["price_level"].value_counts().items():
        p(f"  {lv:<12} {cnt:>5} ({cnt/len(spike)*100:.0f}%)")

    p("")
    p("── Days alive at setup for spike subnets ───────────────────────────────")
    for pct in [25, 50, 75]:
        p(f"  p{pct}: {spike['days_alive'].quantile(pct/100):.0f} days")

    p("")
    p("── Candidate signal thresholds (pool_chg_7d) ───────────────────────────")
    for thr in [5, 10, 15, 20, 30, 50]:
        prec = len(spike[spike["pool_chg_7d"] >= thr]) / max(1, len(fl[fl["pool_chg_7d"] >= thr])) * 100
        rec  = len(spike[spike["pool_chg_7d"] >= thr]) / max(1, len(spike)) * 100
        p(f"  pool_chg_7d >= {thr:>3}%:  precision={prec:>5.1f}%  recall={rec:>5.1f}%")

    p("")
    p("── Candidate signal thresholds (pool_chg_30d) ──────────────────────────")
    for thr in [10, 20, 30, 50, 100]:
        prec = len(spike[spike["pool_chg_30d"] >= thr]) / max(1, len(fl[fl["pool_chg_30d"] >= thr])) * 100
        rec  = len(spike[spike["pool_chg_30d"] >= thr]) / max(1, len(spike)) * 100
        p(f"  pool_chg_30d >= {thr:>3}%:  precision={prec:>5.1f}%  recall={rec:>5.1f}%")

    p("")
    p("── Combined signal (pool_chg_7d + pool_chg_30d) ───────────────────────")
    for t7, t30 in [(5, 10), (10, 20), (10, 30), (15, 30), (20, 50)]:
        mask_spike = (spike["pool_chg_7d"] >= t7) & (spike["pool_chg_30d"] >= t30)
        mask_all   = (fl["pool_chg_7d"]    >= t7) & (fl["pool_chg_30d"]    >= t30)
        prec = mask_spike.sum() / max(1, mask_all.sum()) * 100
        rec  = mask_spike.sum() / max(1, len(spike)) * 100
        p(f"  7d>={t7:>2}% AND 30d>={t30:>3}%:  precision={prec:>5.1f}%  recall={rec:>5.1f}%  setups={mask_spike.sum()}")

    return spike, no_spike


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--db-host", default="localhost")
    parser.add_argument("--db-port", type=int, default=5432)
    parser.add_argument("--db-user", default="tao")
    parser.add_argument("--db-name", default="tao_fund")
    parser.add_argument("--threshold", type=float, default=10.0)
    parser.add_argument("--output", default=None)
    args = parser.parse_args()

    import os
    pw = os.environ.get("POSTGRES_PASSWORD", "")
    engine = create_engine(
        f"postgresql://{args.db_user}:{pw}@{args.db_host}:{args.db_port}/{args.db_name}",
        pool_pre_ping=True,
    )

    print("Loading pool data…", flush=True)
    pool = load_pool_data(engine)
    print(f"Loaded {len(pool):,} rows for {pool['netuid'].nunique()} subnets", flush=True)

    print("Building features (this takes ~2 min)…", flush=True)
    features = build_features(pool)
    print(f"Built {len(features):,} feature rows", flush=True)

    out_file = None
    if args.output:
        Path(args.output).parent.mkdir(parents=True, exist_ok=True)
        out_file = open(args.output, "w")

    analyse(features, threshold=args.threshold, out=out_file)
    # Also run 50x+ analysis
    analyse(features, threshold=50.0, out=out_file)

    if out_file:
        out_file.close()
        print(f"\nReport saved to {args.output}")


if __name__ == "__main__":
    main()
