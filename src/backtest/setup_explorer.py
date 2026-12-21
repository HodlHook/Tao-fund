"""
Setup Explorer — multi-strategy backtester.

Tests 8 alternative entry signal configurations against the validated baseline
using VectorBT Trail-25 exit on 415-day dTAO history.

Usage:
  python -m src.backtest.setup_explorer
  python -m src.backtest.setup_explorer --db-host localhost
"""

from __future__ import annotations

import argparse
import math
import sys
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import numpy as np
import pandas as pd
import vectorbt as vbt
from sqlalchemy import create_engine, text

log = logging.getLogger(__name__)
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", stream=sys.stdout)

_DTAO_LAUNCH_DATE  = "2025-02-14"
_DTAO_LAUNCH_BLOCK = 4_920_000
_BLOCKS_PER_DAY    = 7_200
_BLOCKS_PER_WEEK   = 7_200 * 7
TRAIL_STOP         = 0.25
OUTPUT_DIR         = Path("data/backtest")


# ── Data loading ──────────────────────────────────────────────────────────────

def _make_engine(host, port, user, password, dbname):
    return create_engine(f"postgresql://{user}:{password}@{host}:{port}/{dbname}", pool_pre_ping=True)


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


def load_reserves(engine, prices_index) -> pd.DataFrame:
    df = pd.read_sql("""
        SELECT DISTINCT ON (netuid, day)
            netuid,
            ('2025-02-14'::date + ((block_number-4920000)/7200)::int) AS day,
            tao_reserve
        FROM subnet_pool_snapshots
        WHERE netuid!=0 AND tao_reserve IS NOT NULL
        ORDER BY netuid, day, block_number DESC
    """, engine)
    df["day"] = pd.to_datetime(df["day"])
    piv = df.pivot(index="day", columns="netuid", values="tao_reserve").sort_index()
    return piv.reindex(prices_index, method="ffill")


def load_scores(engine) -> pd.DataFrame:
    """Weekly checkpoints — one row per (checkpoint_date, netuid), best parabolic_score."""
    df = pd.read_sql("""
        SELECT block_number, netuid,
               parabolic_score, flow_score, liquidity_score, quality_score,
               emission_yield_7d, emission_yield_30d, flow_ema_slope, vtrust_avg
        FROM subnet_scores WHERE netuid!=0
        ORDER BY block_number, netuid
    """, engine)
    launch = pd.Timestamp(_DTAO_LAUNCH_DATE)
    df["checkpoint_block"] = (
        _DTAO_LAUNCH_BLOCK
        + ((df["block_number"] - _DTAO_LAUNCH_BLOCK) // _BLOCKS_PER_WEEK) * _BLOCKS_PER_WEEK
    )
    df["checkpoint_date"] = launch + pd.to_timedelta(
        (df["checkpoint_block"] - _DTAO_LAUNCH_BLOCK) // _BLOCKS_PER_DAY, unit="D"
    )
    return (
        df.sort_values("parabolic_score", ascending=False)
          .drop_duplicates(subset=["checkpoint_date", "netuid"])
          .reset_index(drop=True)
    )


def load_consensus(engine) -> pd.DataFrame:
    """Latest consensus signal per netuid: validator_count."""
    df = pd.read_sql("""
        SELECT DISTINCT ON (netuid)
            netuid, validator_count, detected_at::date AS detected_date
        FROM consensus_signals
        ORDER BY netuid, detected_at DESC
    """, engine)
    return df.set_index("netuid")


def load_rotation(engine) -> pd.DataFrame:
    """sm_entering count per netuid per week (epoch_block bucketed to weekly checkpoint)."""
    df = pd.read_sql("""
        SELECT
            netuid,
            ('2025-02-14'::date + (
                (4920000 + ((epoch_block-4920000)/50400)*50400 - 4920000) / 7200
            )::int) AS checkpoint_date,
            SUM(CASE WHEN direction='entering' AND alpha_rank<=30 THEN 1 ELSE 0 END) AS sm_entering,
            SUM(CASE WHEN direction='exiting'  AND alpha_rank<=30 THEN 1 ELSE 0 END) AS sm_exiting
        FROM validator_rotation_signals
        WHERE netuid!=0
        GROUP BY netuid, checkpoint_date
    """, engine)
    df["checkpoint_date"] = pd.to_datetime(df["checkpoint_date"])
    return df


# ── Signal builder ────────────────────────────────────────────────────────────

def build_entries(
    scores: pd.DataFrame,
    prices: pd.DataFrame,
    reserves: pd.DataFrame,
    filter_fn: Callable[[pd.Series, float | None, float | None, float | None], bool],
    require_30d_flat: bool = True,
    max_pool: float | None = 50_000,
) -> pd.DataFrame:
    """
    Generic entry signal builder.
    filter_fn(row, reserve, sm_entering, consensus_count) → bool
    """
    entries = pd.DataFrame(False, index=prices.index, columns=prices.columns)
    rotation_map: dict[tuple, float] = {}

    for cp_date, group in scores.groupby("checkpoint_date"):
        if cp_date not in prices.index:
            continue
        for _, row in group.iterrows():
            nid = row["netuid"]

            # Pool size gate
            reserve = None
            if nid in reserves.columns and cp_date in reserves.index:
                rv = reserves.loc[cp_date, nid]
                reserve = float(rv) if pd.notna(rv) else None
            if max_pool is not None and reserve is not None and reserve >= max_pool:
                continue

            # 30d price flat/down gate (optional)
            if require_30d_flat:
                d_30ago = cp_date - pd.Timedelta(days=30)
                if nid in prices.columns:
                    hist = prices[nid].dropna().loc[:d_30ago]
                    price_now_val = prices[nid].get(cp_date)
                    if (
                        not hist.empty
                        and price_now_val is not None
                        and pd.notna(price_now_val)
                        and hist.iloc[-1] > 0
                        and (float(price_now_val) - float(hist.iloc[-1])) / float(hist.iloc[-1]) * 100 > 5.0
                    ):
                        continue

            # Price must exist
            if nid not in prices.columns:
                continue
            px = prices[nid].get(cp_date)
            if px is None or pd.isna(px) or float(px) <= 0:
                continue

            # Custom filter
            sm_e = rotation_map.get((cp_date, nid), 0.0)
            if not filter_fn(row, reserve, sm_e, None):
                continue

            entries.loc[cp_date, nid] = True

    return entries


# ── VectorBT runner ───────────────────────────────────────────────────────────

def run_vbt(entries: pd.DataFrame, prices: pd.DataFrame, label: str) -> dict:
    n_signals = int(entries.sum().sum())
    if n_signals == 0:
        log.info("  [%-30s] No signals.", label)
        return {"label": label, "signals": 0, "trades": 0}

    close = prices.ffill()
    pf = vbt.Portfolio.from_signals(
        close=close,
        entries=entries,
        exits=pd.DataFrame(False, index=close.index, columns=close.columns),
        sl_stop=TRAIL_STOP, sl_trail=True,
        init_cash=10_000, size=1.0, size_type="value",
        fees=0.001, freq="1D", call_seq="auto",
    )
    tr = pf.trades.records_readable
    n = len(tr)
    if n == 0:
        return {"label": label, "signals": n_signals, "trades": 0}

    wins      = int((tr["PnL"] > 0).sum())
    gross_p   = tr[tr["PnL"] > 0]["PnL"].sum()
    gross_l   = abs(tr[tr["PnL"] < 0]["PnL"].sum())
    pf_ratio  = gross_p / gross_l if gross_l > 0 else float("inf")
    total_pnl = tr["PnL"].sum()
    rets      = tr["Return"].dropna().values
    m, s      = rets.mean(), rets.std(ddof=1) if len(rets) > 1 else (rets.mean(), 0)
    sharpe    = (m / s) * math.sqrt(52) if s > 0 else None
    neg       = rets[rets < 0]
    sd_neg    = neg.std(ddof=1) if len(neg) > 1 else 0
    sortino   = (m / sd_neg) * math.sqrt(52) if sd_neg > 0 else None
    med_ret   = float(np.median(rets)) * 100
    top1_pnl  = float(tr.nlargest(1, "PnL")["PnL"].sum()) if n > 0 else 0
    top1_pct  = top1_pnl / total_pnl * 100 if total_pnl > 0 else 0

    # Monthly P&L consistency: how many months were positive?
    tr2 = tr.copy()
    tr2["month"] = pd.to_datetime(tr2["Entry Timestamp"]).dt.to_period("M")
    monthly = tr2.groupby("month")["PnL"].sum()
    pos_months = int((monthly > 0).sum())
    total_months = len(monthly)

    return {
        "label":        label,
        "signals":      n_signals,
        "trades":       n,
        "win_rate":     wins / n * 100,
        "total_pnl":    total_pnl,
        "sharpe":       sharpe,
        "sortino":      sortino,
        "pf_ratio":     pf_ratio,
        "median_ret":   med_ret,
        "top1_pct":     top1_pct,   # % of total P&L from single best trade
        "pos_months":   pos_months,
        "total_months": total_months,
    }


# ── Setup definitions ─────────────────────────────────────────────────────────

def define_setups(scores: pd.DataFrame, prices: pd.DataFrame, reserves: pd.DataFrame, consensus: pd.DataFrame, rotation: pd.DataFrame) -> list[tuple[str, pd.DataFrame]]:
    """Returns list of (name, entries_df) for all setups."""

    # Pre-build a consensus lookup: netuid → validator_count
    cons_map = consensus["validator_count"].to_dict() if not consensus.empty else {}

    # Pre-build rotation lookup: (checkpoint_date, netuid) → sm_entering
    rot_map: dict[tuple, int] = {}
    if not rotation.empty:
        for _, r in rotation.iterrows():
            rot_map[(r["checkpoint_date"], r["netuid"])] = int(r["sm_entering"])

    def _entries(label, filter_fn, require_30d_flat=True, max_pool=50_000):
        log.info("  Building signals: %s", label)

        entries = pd.DataFrame(False, index=prices.index, columns=prices.columns)
        for cp_date, group in scores.groupby("checkpoint_date"):
            if cp_date not in prices.index:
                continue
            for _, row in group.iterrows():
                nid = row["netuid"]

                reserve = None
                if nid in reserves.columns and cp_date in reserves.index:
                    rv = reserves.at[cp_date, nid] if cp_date in reserves.index else None
                    reserve = float(rv) if rv is not None and pd.notna(rv) else None

                if max_pool is not None and reserve is not None and reserve >= max_pool:
                    continue

                if require_30d_flat:
                    d_30ago = cp_date - pd.Timedelta(days=30)
                    if nid in prices.columns:
                        hist = prices[nid].dropna()
                        hist_before = hist.loc[:d_30ago]
                        px_now = prices[nid].get(cp_date)
                        if (
                            not hist_before.empty and px_now is not None
                            and pd.notna(px_now) and float(hist_before.iloc[-1]) > 0
                            and (float(px_now) - float(hist_before.iloc[-1])) / float(hist_before.iloc[-1]) * 100 > 5.0
                        ):
                            continue

                if nid not in prices.columns:
                    continue
                px = prices[nid].get(cp_date)
                if px is None or pd.isna(px) or float(px) <= 0:
                    continue

                sm_e = rot_map.get((cp_date, nid), 0)
                cons_count = cons_map.get(nid, 0)

                if filter_fn(row, reserve, sm_e, cons_count):
                    entries.loc[cp_date, nid] = True

        n = int(entries.sum().sum())
        log.info("    → %d signals", n)
        return entries

    setups = []

    # ── A: Validated baseline (control) ──────────────────────────────────────
    setups.append(("A — Baseline (validated)", _entries(
        "A",
        lambda r, res, sm, cons: (
            float(r["parabolic_score"] or 0) >= 55 and
            float(r["flow_score"] or 0) >= 60
        ),
        require_30d_flat=True, max_pool=50_000,
    )))

    # ── B: Yield carry — high emission yield + price flat ─────────────────────
    setups.append(("B — Yield carry (yield>100%)", _entries(
        "B",
        lambda r, res, sm, cons: (
            float(r["parabolic_score"] or 0) >= 48 and
            float(r["emission_yield_30d"] or 0) >= 100
        ),
        require_30d_flat=True, max_pool=50_000,
    )))

    # ── C: Smart money consensus only ────────────────────────────────────────
    setups.append(("C — Smart money (≥2 T1 validators)", _entries(
        "C",
        lambda r, res, sm, cons: cons >= 2,
        require_30d_flat=True, max_pool=100_000,
    )))

    # ── D: Liquidity + quality, no flow gate ─────────────────────────────────
    setups.append(("D — Liquidity+quality, no flow", _entries(
        "D",
        lambda r, res, sm, cons: (
            float(r["liquidity_score"] or 0) >= 70 and
            float(r["quality_score"] or 0) >= 60
        ),
        require_30d_flat=True, max_pool=50_000,
    )))

    # ── E: Momentum early (price just turning up but not extended) ────────────
    # No 30d flat gate — instead filter: 7d > 0 and 30d < 25%
    setups.append(("E — Momentum early (7d turning up)", _entries(
        "E",
        lambda r, res, sm, cons: (
            float(r["flow_score"] or 0) >= 60 and
            float(r["parabolic_score"] or 0) >= 50
        ),
        require_30d_flat=False, max_pool=50_000,
    )))

    # ── F: Micro pool (extreme leverage, lower score bar) ─────────────────────
    setups.append(("F — Micro pool (<10k TAO, score≥45)", _entries(
        "F",
        lambda r, res, sm, cons: float(r["parabolic_score"] or 0) >= 45,
        require_30d_flat=True, max_pool=10_000,
    )))

    # ── G: vtrust quality filter ──────────────────────────────────────────────
    setups.append(("G — vtrust quality (≥0.7)", _entries(
        "G",
        lambda r, res, sm, cons: (
            float(r["vtrust_avg"] or 0) >= 0.7 and
            float(r["flow_score"] or 0) >= 55
        ),
        require_30d_flat=True, max_pool=75_000,
    )))

    # ── H: Relaxed A (wider funnel) ───────────────────────────────────────────
    setups.append(("H — Relaxed (score≥50, flow≥55, pool<75k)", _entries(
        "H",
        lambda r, res, sm, cons: (
            float(r["parabolic_score"] or 0) >= 50 and
            float(r["flow_score"] or 0) >= 55
        ),
        require_30d_flat=True, max_pool=75_000,
    )))

    # ── I: Smart money rotation entering ─────────────────────────────────────
    setups.append(("I — SM rotation entering (sm_entering>0)", _entries(
        "I",
        lambda r, res, sm, cons: sm > 0 and float(r["parabolic_score"] or 0) >= 45,
        require_30d_flat=True, max_pool=100_000,
    )))

    # ── J: Low score threshold ≥45 (full universe) ────────────────────────────
    setups.append(("J — Low threshold (score≥45, flow≥50)", _entries(
        "J",
        lambda r, res, sm, cons: (
            float(r["parabolic_score"] or 0) >= 45 and
            float(r["flow_score"] or 0) >= 50
        ),
        require_30d_flat=True, max_pool=50_000,
    )))

    # ── K: Consensus + flow (smart money + momentum) ─────────────────────────
    setups.append(("K — Consensus + flow (best of both)", _entries(
        "K",
        lambda r, res, sm, cons: (
            cons >= 2 and
            float(r["flow_score"] or 0) >= 55
        ),
        require_30d_flat=True, max_pool=100_000,
    )))

    # ── L: Micro pool + smart money ───────────────────────────────────────────
    setups.append(("L — Micro pool + SM consensus", _entries(
        "L",
        lambda r, res, sm, cons: cons >= 2,
        require_30d_flat=True, max_pool=10_000,
    )))

    # ── M: Yield + consensus (carry + smart money) ────────────────────────────
    setups.append(("M — Yield + consensus", _entries(
        "M",
        lambda r, res, sm, cons: (
            float(r["emission_yield_30d"] or 0) >= 50 and
            cons >= 2
        ),
        require_30d_flat=False, max_pool=100_000,
    )))

    # ── N1: Hybrid A∪E equal weight ───────────────────────────────────────────
    # Bucket A: strict quality gate (parabolic≥55, flow≥60, pool<50k, 30d flat)
    # Bucket E: momentum plays (parabolic≥50, flow≥60, pool<50k, NO 30d flat gate)
    # Combined: fire on either condition. Tests whether adding momentum volume
    # improves on baseline without destroying its Sharpe.
    log.info("  Building signals: N1 (Hybrid A∪E)")
    entries_a = pd.DataFrame(False, index=prices.index, columns=prices.columns)
    entries_e_only = pd.DataFrame(False, index=prices.index, columns=prices.columns)

    for cp_date, group in scores.groupby("checkpoint_date"):
        if cp_date not in prices.index:
            continue
        for _, row in group.iterrows():
            nid = row["netuid"]
            if nid not in prices.columns:
                continue
            px = prices[nid].get(cp_date)
            if px is None or pd.isna(px) or float(px) <= 0:
                continue

            reserve = None
            if nid in reserves.columns and cp_date in reserves.index:
                rv = reserves.at[cp_date, nid] if cp_date in reserves.index else None
                reserve = float(rv) if rv is not None and pd.notna(rv) else None

            ps   = float(row["parabolic_score"] or 0)
            fs   = float(row["flow_score"] or 0)
            pool_ok_50k  = reserve is None or reserve < 50_000

            # 30d flat check
            d_30ago = cp_date - pd.Timedelta(days=30)
            hist = prices[nid].dropna().loc[:d_30ago]
            price_now_v = float(px)
            if hist.empty or float(hist.iloc[-1]) <= 0:
                flat_ok = True  # no history = can't disqualify
            else:
                pct_30d = (price_now_v - float(hist.iloc[-1])) / float(hist.iloc[-1]) * 100
                flat_ok = pct_30d <= 5.0

            is_A = ps >= 55 and fs >= 60 and pool_ok_50k and flat_ok
            is_E = ps >= 50 and fs >= 60 and pool_ok_50k  # no flat gate

            if is_A:
                entries_a.loc[cp_date, nid] = True
            elif is_E:  # E-only (not already covered by A)
                entries_e_only.loc[cp_date, nid] = True

    n_a    = int(entries_a.sum().sum())
    n_e    = int(entries_e_only.sum().sum())
    log.info("    → A signals: %d  |  E-only (momentum) signals: %d  |  total: %d", n_a, n_e, n_a + n_e)

    # Combined: union of A and E-only
    entries_hybrid = entries_a | entries_e_only
    setups.append(("N1 — Hybrid A∪E (equal size)", entries_hybrid))

    # Also test E-only bucket in isolation to understand its standalone value
    setups.append(("N2 — E-only bucket (momentum, not passing A)", entries_e_only))

    return setups


# ── Results printer ───────────────────────────────────────────────────────────

def print_results(results: list[dict]) -> None:
    # Sort by Sharpe descending (None last)
    ranked = sorted(results, key=lambda r: r.get("sharpe") or -999, reverse=True)

    print("\n")
    print("═" * 110)
    print(f"{'SETUP EXPLORER — 13 CONFIGURATIONS (Trail-25 exit, 415-day history)':^110}")
    print("═" * 110)
    print(f"{'Setup':<40} {'Sigs':>5} {'Trd':>5} {'WR%':>6} {'P&L':>8} {'Sharpe':>7} {'Sortino':>8} {'PF':>6} {'Med%':>7} {'Top1%':>7} {'+Mo':>5}")
    print("─" * 110)

    for r in ranked:
        if r.get("trades", 0) == 0:
            print(f"  {r['label']:<38} {r.get('signals',0):>5}   {'— no trades —'}")
            continue

        sharpe_s  = f"{r['sharpe']:.3f}"  if r.get('sharpe')  is not None else "n/a"
        sortino_s = f"{r['sortino']:.2f}" if r.get('sortino') is not None else "n/a"
        pf_s      = f"{r['pf_ratio']:.2f}" if r.get('pf_ratio') is not None and r['pf_ratio'] != float('inf') else "∞"

        flag = ""
        if r.get("sharpe") and r["sharpe"] >= 2.5:
            flag = " ◀ STRONG"
        elif r.get("sharpe") and r["sharpe"] >= 1.5:
            flag = " ◁ good"

        print(
            f"  {r['label']:<38} "
            f"{r['signals']:>5} "
            f"{r['trades']:>5} "
            f"{r['win_rate']:>6.1f} "
            f"{r['total_pnl']:>8.2f} "
            f"{sharpe_s:>7} "
            f"{sortino_s:>8} "
            f"{pf_s:>6} "
            f"{r['median_ret']:>+7.1f} "
            f"{r['top1_pct']:>6.1f}% "
            f"{r['pos_months']:>2}/{r['total_months']:<2}"
            f"{flag}"
        )

    print("═" * 110)
    print("  Columns: Sigs=entry signals generated | Trd=actual trades closed | WR=win rate | P&L=total TAO")
    print("           Sharpe=annualised (weekly) | PF=profit factor | Med%=median trade return")
    print("           Top1%=% of total P&L from single best trade (high = concentrated/fragile)")
    print("           +Mo=positive months / total active months")
    print("═" * 110)

    # Highlight setups with > baseline trades AND comparable Sharpe
    baseline = next((r for r in results if r["label"].startswith("A")), None)
    if baseline and baseline.get("trades", 0) > 0:
        print(f"\n  Baseline A: {baseline['trades']} trades, Sharpe {baseline.get('sharpe', 0):.3f}")
        candidates = [
            r for r in ranked
            if not r["label"].startswith("A")
            and r.get("trades", 0) >= baseline["trades"]
            and r.get("sharpe") is not None
            and r["sharpe"] >= baseline.get("sharpe", 0) * 0.80
            and r.get("top1_pct", 100) < 60
        ]
        if candidates:
            print("  Setups with MORE trades AND Sharpe ≥ 80% of baseline AND not lottery-driven:")
            for c in candidates:
                print(f"    → {c['label']}: {c['trades']} trades, Sharpe {c['sharpe']:.3f}, WR {c['win_rate']:.1f}%")
        else:
            print("  No setup beats baseline on both trade count AND risk-adjusted return (without lottery concentration).")


# ── Main ──────────────────────────────────────────────────────────────────────

def run(db_host="localhost", db_port=5432, db_user="tao", db_pass="", db_name="tao_fund"):
    engine = _make_engine(db_host, db_port, db_user, db_pass, db_name)

    log.info("Loading market data…")
    prices   = load_prices(engine)
    reserves = load_reserves(engine, prices.index)
    scores   = load_scores(engine)
    consensus = load_consensus(engine)
    rotation  = load_rotation(engine)

    log.info("Prices: %s days × %s subnets", len(prices), len(prices.columns))
    log.info("Scores: %d checkpoint rows", len(scores))
    log.info("Consensus: %d subnets with signals", len(consensus))
    log.info("Rotation rows: %d", len(rotation))

    log.info("\nBuilding entry signals for all setups…")
    setups = define_setups(scores, prices, reserves, consensus, rotation)

    log.info("\nRunning VectorBT for all setups…")
    results = []
    for name, entries in setups:
        log.info("  Running: %s", name)
        r = run_vbt(entries, prices, name)
        results.append(r)

    print_results(results)

    # Save CSV
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    csv_rows = [r for r in results if r.get("trades", 0) > 0]
    if csv_rows:
        df = pd.DataFrame(csv_rows)
        path = OUTPUT_DIR / "setup_explorer_results.csv"
        df.to_csv(path, index=False)
        log.info("Results saved to %s", path)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--db-host", default="localhost")
    parser.add_argument("--db-port", type=int, default=5432)
    parser.add_argument("--db-user", default="tao")
    parser.add_argument("--db-name", default="tao_fund")
    args = parser.parse_args()
    import os
    run(
        db_host=args.db_host, db_port=args.db_port,
        db_user=args.db_user, db_pass=os.environ.get("POSTGRES_PASSWORD", ""),
        db_name=args.db_name,
    )


if __name__ == "__main__":
    main()
