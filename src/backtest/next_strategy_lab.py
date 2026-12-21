"""
Next Strategy Lab — VectorBT exploration of new strategy ideas.

This script tests the next wave of ideas after the filter research mostly failed.
It focuses on strategy SHAPES that are expressible from existing historical data:

  1. A baseline
  2. N2 baseline
  3. C1 baseline
  4. N2-v2: score-slope improvement
  5. A-v2: delayed confirmation (3d / 7d)
  6. C1-core: price within 0-10% of EMA floor
  7. C1-loose: price 10-30% above EMA floor
  8. Score-recovery reversal
  9. Reserve-first accumulation
  10. Second-leg continuation

Deliberately NOT included here:
  - subnet cooldown after a losing trade: outcome-dependent/path-dependent, better in a custom simulator
  - class-based sizing: portfolio construction question, not a clean entry-signal question

Exit for all tests here: Trail-25 (VectorBT native), so entries are compared apples-to-apples.

Usage:
  NUMBA_DISABLE_JIT=1 python -m src.backtest.next_strategy_lab
"""

from __future__ import annotations

import argparse
import logging
import math
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import vectorbt as vbt
from sqlalchemy import create_engine

from src.backtest.hybrid_backtest import (
    build_buckets,
    load_prices,
    load_reserves,
    load_scores,
)
from src.backtest.strategy_c1_backtest import build_strategy_c1, _ema_floor

log = logging.getLogger(__name__)
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
    stream=sys.stdout,
)

OUTPUT_DIR = Path("data/backtest")
TRAIL_STOP = 0.25
SIZE_A = 1.0
SIZE_N2 = 0.5
SIZE_C1 = 0.5


def _make_engine(db_host: str, db_port: int, db_user: str, db_pass: str, db_name: str):
    return create_engine(
        f"postgresql://{db_user}:{db_pass}@{db_host}:{db_port}/{db_name}",
        pool_pre_ping=True,
    )


def _stats_from_trades(tr: pd.DataFrame, label: str, size_tao: float) -> dict:
    if len(tr) == 0:
        return {"label": label, "trades": 0}
    wins = int((tr["PnL"] > 0).sum())
    gross_p = tr[tr["PnL"] > 0]["PnL"].sum()
    gross_l = abs(tr[tr["PnL"] < 0]["PnL"].sum())
    pf = gross_p / gross_l if gross_l > 0 else float("inf")
    pnl = tr["PnL"].sum()
    rets = tr["Return"].dropna().values
    mean = rets.mean()
    std = rets.std(ddof=1) if len(rets) > 1 else 0
    sharpe = (mean / std) * math.sqrt(52) if std > 0 else None
    median_ret = float(np.median(rets)) * 100 if len(rets) else 0.0
    avg_win = float(rets[rets > 0].mean()) * 100 if (rets > 0).any() else 0.0
    avg_loss = float(rets[rets < 0].mean()) * 100 if (rets < 0).any() else 0.0
    return {
        "label": label,
        "signals": len(tr),
        "trades": len(tr),
        "win_rate": wins / len(tr) * 100,
        "total_pnl": pnl,
        "sharpe": sharpe,
        "pf_ratio": pf,
        "median_ret": median_ret,
        "avg_win": avg_win,
        "avg_loss": avg_loss,
        "size_tao": size_tao,
    }


def _run_vbt(entries: pd.DataFrame, prices: pd.DataFrame, size_tao: float, label: str) -> dict:
    n_signals = int(entries.sum().sum())
    if n_signals == 0:
        return {"label": label, "signals": 0, "trades": 0}

    close = prices.ffill()
    size_df = pd.DataFrame(size_tao, index=close.index, columns=close.columns)
    pf = vbt.Portfolio.from_signals(
        close=close,
        entries=entries,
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
    return _stats_from_trades(tr, label, size_tao)


def _score_features(scores: pd.DataFrame) -> pd.DataFrame:
    df = scores.sort_values(["netuid", "checkpoint_date"]).copy()
    df["score_prev_1"] = df.groupby("netuid")["parabolic_score"].shift(1)
    df["score_prev_2"] = df.groupby("netuid")["parabolic_score"].shift(2)
    df["flow_prev_1"] = df.groupby("netuid")["flow_score"].shift(1)
    df["flow_prev_2"] = df.groupby("netuid")["flow_score"].shift(2)
    df["score_slope_1"] = df["parabolic_score"] - df["score_prev_1"]
    return df


def _pct_change_at(series: pd.Series, date: pd.Timestamp, lookback_days: int) -> float | None:
    hist_now = series.dropna().loc[:date]
    if hist_now.empty:
        return None
    now = float(hist_now.iloc[-1])
    past = series.dropna().loc[: date - pd.Timedelta(days=lookback_days)]
    if past.empty:
        return None
    past_v = float(past.iloc[-1])
    if past_v <= 0:
        return None
    return (now - past_v) / past_v * 100


def _build_a_delayed(
    entries_a: pd.DataFrame,
    prices: pd.DataFrame,
    reserves: pd.DataFrame,
    delay_days: int,
) -> pd.DataFrame:
    delayed = pd.DataFrame(False, index=prices.index, columns=prices.columns)
    for (cp_date, nid), val in entries_a.stack().items():
        if not val or nid not in prices.columns:
            continue
        target = cp_date + pd.Timedelta(days=delay_days)
        future_prices = prices[nid].dropna().loc[:target]
        if future_prices.empty:
            continue
        future_candidates = future_prices.loc[target : target]
        if future_candidates.empty:
            future_candidates = prices[nid].dropna().loc[target - pd.Timedelta(days=2): target + pd.Timedelta(days=2)]
        if future_candidates.empty:
            continue
        actual_date = future_candidates.index[0]
        entry_px = prices.at[cp_date, nid] if cp_date in prices.index else None
        conf_px = prices.at[actual_date, nid] if actual_date in prices.index else None
        if pd.isna(entry_px) or pd.isna(conf_px) or float(entry_px) <= 0 or float(conf_px) <= 0:
            continue

        reserve_ok = True
        if nid in reserves.columns:
            r0 = reserves.at[cp_date, nid] if cp_date in reserves.index else np.nan
            r1 = reserves.at[actual_date, nid] if actual_date in reserves.index else np.nan
            if pd.notna(r0) and pd.notna(r1):
                reserve_ok = float(r1) >= float(r0)

        if float(conf_px) >= float(entry_px) and reserve_ok:
            delayed.loc[actual_date, nid] = True
    return delayed


def _build_c1_split(
    prices: pd.DataFrame,
    reserves: pd.DataFrame,
    floor_low: float,
    floor_high: float,
    pchg7_min: float = 5.0,
    rchg7_min: float = 5.0,
    range30_max: float = 50.0,
    pool_max_tao: float = 50_000.0,
) -> pd.DataFrame:
    entries = pd.DataFrame(False, index=prices.index, columns=prices.columns)
    for netuid in prices.columns:
        p = prices[netuid].dropna()
        if len(p) < 45:
            continue
        r = reserves[netuid].dropna() if netuid in reserves.columns else pd.Series(dtype=float)
        r_aligned = r.reindex(p.index, method="ffill")

        for i in range(40, len(p)):
            t = p.index[i]
            p0 = float(p.iloc[i])
            if p0 <= 0:
                continue
            res = float(r_aligned.iloc[i]) if not pd.isna(r_aligned.iloc[i]) else None
            if res is None or res > pool_max_tao:
                continue
            floor = _ema_floor(p, i)
            if floor is None or floor <= 0:
                continue
            pct_above_floor = (p0 - floor) / floor * 100
            if pct_above_floor < floor_low or pct_above_floor > floor_high:
                continue
            p7 = float(p.iloc[i - 7]) if i >= 7 and not pd.isna(p.iloc[i - 7]) else None
            if p7 is None or p7 <= 0:
                continue
            if (p0 - p7) / p7 * 100 < pchg7_min:
                continue
            r7 = float(r_aligned.iloc[i - 7]) if i >= 7 and not pd.isna(r_aligned.iloc[i - 7]) else None
            if r7 is None or r7 <= 0:
                continue
            if (res - r7) / r7 * 100 < rchg7_min:
                continue
            w30 = p.iloc[max(0, i - 31): i - 1]
            if len(w30) < 14:
                continue
            low30 = float(w30.min())
            high30 = float(w30.max())
            if low30 <= 0:
                continue
            if (high30 - low30) / low30 * 100 > range30_max:
                continue
            entries.loc[t, netuid] = True
    return entries


def _build_from_score_rows(
    score_rows: pd.DataFrame,
    prices: pd.DataFrame,
    reserves: pd.DataFrame,
    label: str,
) -> pd.DataFrame:
    entries = pd.DataFrame(False, index=prices.index, columns=prices.columns)
    n = 0
    for _, row in score_rows.iterrows():
        cp_date = row["checkpoint_date"]
        nid = int(row["netuid"])
        if cp_date not in prices.index or nid not in prices.columns:
            continue
        px = prices.at[cp_date, nid]
        if pd.isna(px) or float(px) <= 0:
            continue
        reserve = reserves.at[cp_date, nid] if nid in reserves.columns and cp_date in reserves.index else np.nan
        if pd.notna(reserve) and float(reserve) >= 50_000:
            continue
        entries.loc[cp_date, nid] = True
        n += 1
    log.info("%s: %d signals", label, n)
    return entries


def _build_score_recovery(scores: pd.DataFrame, prices: pd.DataFrame, reserves: pd.DataFrame) -> pd.DataFrame:
    df = scores.copy()
    # Recently weak, now recovered, still not extended.
    mask = (
        (df["parabolic_score"] >= 55) &
        (df["flow_score"] >= 60) &
        ((df["score_prev_1"] < 40) | (df["score_prev_2"] < 40))
    )
    filtered = []
    for _, row in df.loc[mask].iterrows():
        cp_date = row["checkpoint_date"]
        nid = int(row["netuid"])
        if nid not in prices.columns or cp_date not in prices.index:
            continue
        pchg30 = _pct_change_at(prices[nid].dropna(), cp_date, 30)
        if pchg30 is not None and pchg30 > 10:
            continue
        pchg7 = _pct_change_at(prices[nid].dropna(), cp_date, 7)
        if pchg7 is None or pchg7 < 0:
            continue
        filtered.append(row)
    return _build_from_score_rows(pd.DataFrame(filtered), prices, reserves, "Score-recovery reversal")


def _build_reserve_first(scores: pd.DataFrame, prices: pd.DataFrame, reserves: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for _, row in scores.iterrows():
        cp_date = row["checkpoint_date"]
        nid = int(row["netuid"])
        if nid not in reserves.columns or cp_date not in reserves.index:
            continue
        ps = float(row["parabolic_score"] or 0)
        fs = float(row["flow_score"] or 0)
        if not (45 <= ps <= 58 and fs >= 50):
            continue
        r_now = reserves.at[cp_date, nid]
        r_7 = reserves[nid].dropna().loc[: cp_date - pd.Timedelta(days=7)]
        r_14 = reserves[nid].dropna().loc[: cp_date - pd.Timedelta(days=14)]
        if r_7.empty or r_14.empty or pd.isna(r_now):
            continue
        r7 = float(r_7.iloc[-1])
        r14 = float(r_14.iloc[-1])
        r0 = float(r_now)
        if min(r14, r7, r0) <= 0:
            continue
        if not (r0 > r7 > r14):
            continue
        pchg30 = _pct_change_at(prices[nid].dropna(), cp_date, 30)
        if pchg30 is None or pchg30 > 5:
            continue
        rows.append(row)
    return _build_from_score_rows(pd.DataFrame(rows), prices, reserves, "Reserve-first accumulation")


def _build_second_leg(scores: pd.DataFrame, prices: pd.DataFrame, reserves: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for _, row in scores.iterrows():
        cp_date = row["checkpoint_date"]
        nid = int(row["netuid"])
        if nid not in prices.columns or cp_date not in prices.index:
            continue
        s = prices[nid].dropna()
        hist = s.loc[:cp_date]
        if len(hist) < 60:
            continue
        pchg60 = _pct_change_at(s, cp_date, 60)
        pchg14 = _pct_change_at(s, cp_date, 14)
        if pchg60 is None or pchg14 is None:
            continue
        # Big rebound already happened, but recent range tightened again.
        win30 = hist.iloc[-30:]
        if len(win30) < 20:
            continue
        low30 = float(win30.min())
        high30 = float(win30.max())
        if low30 <= 0:
            continue
        range30 = (high30 - low30) / low30 * 100
        if not (pchg60 >= 30 and 5 <= pchg14 <= 25 and range30 <= 25):
            continue
        if float(row["flow_score"] or 0) < 60:
            continue
        # fresh reserve growth
        if nid not in reserves.columns:
            continue
        r_now = reserves.at[cp_date, nid] if cp_date in reserves.index else np.nan
        r_7 = reserves[nid].dropna().loc[: cp_date - pd.Timedelta(days=7)]
        if r_7.empty or pd.isna(r_now):
            continue
        r7 = float(r_7.iloc[-1])
        if r7 <= 0 or float(r_now) <= r7:
            continue
        rows.append(row)
    return _build_from_score_rows(pd.DataFrame(rows), prices, reserves, "Second-leg continuation")


def build_setups(prices: pd.DataFrame, reserves: pd.DataFrame, scores: pd.DataFrame) -> list[tuple[str, pd.DataFrame, float]]:
    score_df = _score_features(scores)
    entries_a, entries_n2 = build_buckets(scores, prices, reserves)
    entries_c1 = build_strategy_c1(prices, reserves)

    setups: list[tuple[str, pd.DataFrame, float]] = [
        ("A baseline", entries_a, SIZE_A),
        ("N2 baseline", entries_n2, SIZE_N2),
        ("C1 baseline", entries_c1, SIZE_C1),
    ]

    # N2-v2: only when parabolic score is improving vs prior checkpoint.
    n2_v2 = pd.DataFrame(False, index=prices.index, columns=prices.columns)
    for _, row in score_df.iterrows():
        cp_date = row["checkpoint_date"]
        nid = int(row["netuid"])
        if cp_date in n2_v2.index and nid in n2_v2.columns and bool(entries_n2.loc[cp_date, nid]):
            if pd.notna(row["score_slope_1"]) and float(row["score_slope_1"]) > 0:
                n2_v2.loc[cp_date, nid] = True
    setups.append(("N2-v2 score-slope > 0", n2_v2, SIZE_N2))

    # A-v2 delayed confirmation
    setups.append(("A-v2 delayed confirm 3d", _build_a_delayed(entries_a, prices, reserves, 3), SIZE_A))
    setups.append(("A-v2 delayed confirm 7d", _build_a_delayed(entries_a, prices, reserves, 7), SIZE_A))

    # C1 quality split
    setups.append(("C1-core floor 0-10%", _build_c1_split(prices, reserves, 0, 10), SIZE_C1))
    setups.append(("C1-loose floor 10-30%", _build_c1_split(prices, reserves, 10, 30), SIZE_C1))

    # New shapes
    setups.append(("Score-recovery reversal", _build_score_recovery(score_df, prices, reserves), SIZE_A))
    setups.append(("Reserve-first accumulation", _build_reserve_first(score_df, prices, reserves), SIZE_N2))
    setups.append(("Second-leg continuation", _build_second_leg(score_df, prices, reserves), SIZE_C1))

    return setups


def print_results(results: list[dict]) -> None:
    ranked = sorted(results, key=lambda r: r.get("sharpe") or -999, reverse=True)
    print("\n" + "═" * 120)
    print(f"{'NEXT STRATEGY LAB — VECTORBT':^120}")
    print("═" * 120)
    print(f"{'Setup':<34} {'Trades':>6} {'WR%':>7} {'Total PnL':>11} {'Sharpe':>8} {'PF':>8} {'Med%':>8} {'AvgWin%':>9} {'AvgLoss%':>10}")
    print("─" * 120)
    for r in ranked:
        if r.get("trades", 0) == 0:
            print(f"{r['label']:<34} {'0':>6} {'-':>7} {'-':>11} {'-':>8} {'-':>8} {'-':>8} {'-':>9} {'-':>10}")
            continue
        sharpe_s = f"{r['sharpe']:.3f}" if r.get("sharpe") is not None else "n/a"
        pf_s = f"{r['pf_ratio']:.2f}" if r.get("pf_ratio") != float("inf") else "∞"
        print(
            f"{r['label']:<34} {r['trades']:>6} {r['win_rate']:>6.1f}%"
            f" {r['total_pnl']:>+11.2f} {sharpe_s:>8} {pf_s:>8}"
            f" {r['median_ret']:>+7.1f}% {r['avg_win']:>+8.1f}% {r['avg_loss']:>+9.1f}%"
        )
    print("═" * 120)


def run(
    db_host: str = "localhost",
    db_port: int = 5432,
    db_user: str = "tao",
    db_pass: str = "",
    db_name: str = "tao_fund",
) -> None:
    eng = _make_engine(db_host, db_port, db_user, db_pass, db_name)

    log.info("Loading data…")
    prices = load_prices(eng)
    reserves = load_reserves(eng, prices.index)
    scores = load_scores(eng)
    log.info("Prices: %d days × %d subnets", len(prices), len(prices.columns))

    log.info("Building strategy setups…")
    setups = build_setups(prices, reserves, scores)

    log.info("Running %d VectorBT comparisons…", len(setups))
    results = []
    for label, entries, size_tao in setups:
        n_signals = int(entries.sum().sum())
        log.info("  %s: %d signals", label, n_signals)
        results.append(_run_vbt(entries, prices, size_tao=size_tao, label=label))

    print_results(results)

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    out = pd.DataFrame(results)
    out.to_csv(OUTPUT_DIR / "next_strategy_lab.csv", index=False)
    log.info("Saved to %s", OUTPUT_DIR / "next_strategy_lab.csv")


def main() -> None:
    parser = argparse.ArgumentParser(description="VectorBT lab for next strategy ideas")
    parser.add_argument("--db-host", default="localhost")
    parser.add_argument("--db-port", type=int, default=5432)
    parser.add_argument("--db-user", default="tao")
    parser.add_argument("--db-name", default="tao_fund")
    args = parser.parse_args()
    run(
        db_host=args.db_host,
        db_port=args.db_port,
        db_user=args.db_user,
        db_pass=os.environ.get("POSTGRES_PASSWORD", ""),
        db_name=args.db_name,
    )


if __name__ == "__main__":
    main()
