"""
Approved strategy helpers

Current approved stack from research:
  - A  : delayed confirm 3d
  - N2 : N2-v3 early momentum filter
  - C1 : unchanged entry, partial take-profit handled by simulator

Approved exit map:
  - A  -> V0 / Trail-25
  - N2 -> V4 / score-decay tighten to 15%
  - C1 -> V0 / Trail-25 + partial take-profit
"""

from __future__ import annotations

import pandas as pd

from src.backtest.hybrid_backtest import build_buckets
from src.backtest.next_strategy_lab import _build_a_delayed, _score_features
from src.backtest.strategy_c1_backtest import build_strategy_c1

APPROVED_EXIT_BY_STRATEGY = {
    "A": "V0",
    "N2": "V4",
    "C1": "V0",
}


def build_n2_v2(entries_n2: pd.DataFrame, scores: pd.DataFrame) -> pd.DataFrame:
    """N2-v2 = existing N2 entries, but only when score slope vs prior checkpoint is positive."""
    score_df = _score_features(scores)
    out = pd.DataFrame(False, index=entries_n2.index, columns=entries_n2.columns)
    for _, row in score_df.iterrows():
        cp_date = row["checkpoint_date"]
        nid = int(row["netuid"])
        if cp_date not in out.index or nid not in out.columns:
            continue
        if not bool(entries_n2.loc[cp_date, nid]):
            continue
        if pd.notna(row["score_slope_1"]) and float(row["score_slope_1"]) > 0:
            out.loc[cp_date, nid] = True
    return out


def build_n2_v3(entries_n2: pd.DataFrame, scores: pd.DataFrame, prices: pd.DataFrame) -> pd.DataFrame:
    """
    N2-v3 candidate from strategy_filter_lab:
      - starts from N2-v2 score-slope > 0
      - parabolic score >= 55
      - 7d price change between +5% and +50%
      - 30d price change <= +50%

    This keeps N2 in early momentum and avoids overextended chases.
    """
    score_df = _score_features(scores)
    n2_v2 = build_n2_v2(entries_n2, scores)
    out = pd.DataFrame(False, index=entries_n2.index, columns=entries_n2.columns)

    for _, row in score_df.iterrows():
        cp_date = row["checkpoint_date"]
        nid = int(row["netuid"])
        if cp_date not in out.index or nid not in out.columns:
            continue
        if not bool(n2_v2.loc[cp_date, nid]):
            continue
        if float(row["parabolic_score"] or 0) < 55:
            continue
        if nid not in prices.columns:
            continue
        px = prices[nid].get(cp_date)
        if px is None or pd.isna(px) or float(px) <= 0:
            continue

        hist_7 = prices[nid].dropna().loc[: cp_date - pd.Timedelta(days=7)]
        hist_30 = prices[nid].dropna().loc[: cp_date - pd.Timedelta(days=30)]
        if hist_7.empty or hist_30.empty:
            continue
        p7 = float(hist_7.iloc[-1])
        p30 = float(hist_30.iloc[-1])
        if p7 <= 0 or p30 <= 0:
            continue
        pchg7 = (float(px) - p7) / p7 * 100
        pchg30 = (float(px) - p30) / p30 * 100
        if 5 <= pchg7 <= 50 and pchg30 <= 50:
            out.loc[cp_date, nid] = True
    return out


def build_approved_entries(
    scores: pd.DataFrame,
    prices: pd.DataFrame,
    reserves: pd.DataFrame,
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """
    Returns approved entry sets:
      A  = delayed confirm 3d
      N2 = N2-v3 early momentum filter
      C1 = unchanged
    """
    entries_a_base, entries_n2_base = build_buckets(scores, prices, reserves)
    entries_a = _build_a_delayed(entries_a_base, prices, reserves, 3)
    entries_n2 = build_n2_v3(entries_n2_base, scores, prices)
    entries_c1 = build_strategy_c1(prices, reserves)
    return entries_a, entries_n2, entries_c1
