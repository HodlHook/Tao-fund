"""
Macro Filter Backtest — TAO ecosystem trend as a signal amplifier/gate

Tests whether individual subnet prices move with a broad ecosystem trend,
and if so, whether technical indicators on that trend improve entry quality
for Strategy A and N2 (C1 is less affected since it buys crashed subnets).

Part 1 — Correlation:
  Build a composite ecosystem index (equal-weight daily return of all subnets).
  Test: how correlated is each individual subnet with this index?
  If high → subnet prices are largely derivatives of macro trend → filter makes sense.

Part 2 — Indicator gate:
  Apply each indicator's bullish/bearish signal at entry date as a gate.
  Only take entries when macro says "bullish." Compare vs unfiltered baseline.

  Indicators tested on composite ecosystem index:
    Moving averages : Price > SMA(7), SMA(14), SMA(30), EMA(14), EMA(21)
    RSI(14)         : > 40,  > 50,  > 60
    MACD(12,26,9)   : MACD > signal line  |  MACD > 0
    Bollinger(20,2) : Price above midline (SMA20)
    Stochastic(14)  : %K > 50
    Williams %R(14) : %R > -50
    ATR             : ATR(7) < ATR(21)  (volatility contracting = safer)
    Divergence      : Bullish div (price low but RSI high)  |  No bearish div

Exit strategy: Trail-25 unchanged — only the ENTRY gate changes.

Usage:
  python -m src.backtest.macro_filter_backtest
  python -m src.backtest.macro_filter_backtest --db-host localhost
"""

from __future__ import annotations

import argparse
import logging
import math
import os
import sys
from pathlib import Path

import pandas as pd
import numpy as np
from sqlalchemy import create_engine, text

from src.backtest.hybrid_backtest import (
    build_buckets,
    load_prices,
    load_reserves,
    load_scores,
)
from src.backtest.strategy_c1_backtest import build_strategy_c1

log = logging.getLogger(__name__)
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
    stream=sys.stdout,
)

TRAIL_STOP    = 0.25
POOL_EXIT_MAX = 150_000.0
OUTPUT_DIR    = Path("data/backtest")


# ── Composite ecosystem index ─────────────────────────────────────────────────

def build_index(prices: pd.DataFrame) -> pd.Series:
    """
    Median-return composite index of all subnet prices.
    Day 0 = 100. Uses median (not mean) to be robust against extreme launch-day
    returns when a new subnet goes from near-zero to some price.
    Daily returns are also clipped to [-50%, +100%] to remove data outliers.
    """
    daily_ret = prices.pct_change().clip(lower=-0.50, upper=1.00)
    # Use cross-sectional median; require at least 20 subnets with data
    med_ret = daily_ret.apply(
        lambda row: row.dropna().median() if row.dropna().count() >= 20 else float("nan"),
        axis=1,
    )
    index = (1 + med_ret.fillna(0)).cumprod() * 100
    index.name = "eco_index"
    return index


def build_tvl(eng) -> pd.Series:
    """Total TAO reserve across all subnets per day."""
    df = pd.read_sql("""
        SELECT ('2025-02-14'::date + ((block_number - 4920000) / 7200)::int) AS day,
               SUM(tao_reserve) AS total_tao
        FROM subnet_pool_snapshots
        WHERE netuid != 0 AND tao_reserve > 0
        GROUP BY 1 ORDER BY 1
    """, eng)
    df["day"] = pd.to_datetime(df["day"])
    s = df.set_index("day")["total_tao"].astype(float)
    s.name = "tvl"
    return s


# ── Technical indicators (pure pandas, no external lib) ───────────────────────

def _sma(s: pd.Series, n: int) -> pd.Series:
    return s.rolling(n, min_periods=n).mean()

def _ema(s: pd.Series, n: int) -> pd.Series:
    return s.ewm(span=n, adjust=False).mean()

def _rsi(s: pd.Series, n: int = 14) -> pd.Series:
    delta  = s.diff()
    gain   = delta.clip(lower=0)
    loss   = (-delta).clip(lower=0)
    avg_g  = gain.ewm(com=n - 1, adjust=False).mean()
    avg_l  = loss.ewm(com=n - 1, adjust=False).mean()
    rs     = avg_g / avg_l.replace(0, float("nan"))
    return 100 - (100 / (1 + rs))

def _macd(s: pd.Series, fast: int = 12, slow: int = 26, signal: int = 9):
    macd_line   = _ema(s, fast) - _ema(s, slow)
    signal_line = _ema(macd_line, signal)
    return macd_line, signal_line

def _bollinger(s: pd.Series, n: int = 20, k: float = 2.0):
    mid   = _sma(s, n)
    sigma = s.rolling(n, min_periods=n).std()
    return mid, mid + k * sigma, mid - k * sigma

def _stochastic(s: pd.Series, k_period: int = 14, d_period: int = 3):
    low_k  = s.rolling(k_period, min_periods=k_period).min()
    high_k = s.rolling(k_period, min_periods=k_period).max()
    denom  = (high_k - low_k).replace(0, float("nan"))
    pct_k  = 100 * (s - low_k) / denom
    pct_d  = pct_k.rolling(d_period).mean()
    return pct_k, pct_d

def _williams_r(s: pd.Series, n: int = 14) -> pd.Series:
    high_n = s.rolling(n, min_periods=n).max()
    low_n  = s.rolling(n, min_periods=n).min()
    denom  = (high_n - low_n).replace(0, float("nan"))
    return -100 * (high_n - s) / denom

def _atr(s: pd.Series, n: int = 14) -> pd.Series:
    # Without OHLC, approximate ATR as rolling std of daily returns × price
    daily_range = s.diff().abs()
    return daily_range.rolling(n, min_periods=n).mean()

def _divergence_signals(s: pd.Series, rsi: pd.Series, n: int = 14) -> pd.DataFrame:
    """
    Detect bullish / bearish divergences.
    Bullish : price makes lower low over n days, RSI makes higher low  (momentum improving)
    Bearish : price makes higher high over n days, RSI makes lower high (momentum weakening)
    """
    p_low_n   = s.rolling(n).min()
    p_high_n  = s.rolling(n).max()
    r_low_n   = rsi.rolling(n).min()
    r_high_n  = rsi.rolling(n).max()

    # Bullish: current price near low AND RSI NOT near low
    at_price_low = (s <= p_low_n * 1.02)
    rsi_not_low  = (rsi > r_low_n + 5)
    bullish_div  = at_price_low & rsi_not_low

    # Bearish: current price near high AND RSI NOT near high
    at_price_high = (s >= p_high_n * 0.98)
    rsi_not_high  = (rsi < r_high_n - 5)
    bearish_div   = at_price_high & rsi_not_high

    return pd.DataFrame({"bullish": bullish_div, "bearish": bearish_div})


def build_macro_signals(index: pd.Series) -> pd.DataFrame:
    """
    Compute all indicator bullish/bearish states for each day.
    Returns DataFrame[date → indicator_name → bool (True=bullish)].
    """
    rsi14          = _rsi(index, 14)
    macd_l, macd_s = _macd(index)
    bb_mid, _, _   = _bollinger(index, 20)
    stoch_k, _     = _stochastic(index, 14)
    willr14        = _williams_r(index, 14)
    atr7           = _atr(index, 7)
    atr21          = _atr(index, 21)
    div_signals    = _divergence_signals(index, rsi14, 14)

    signals = pd.DataFrame(index=index.index)
    signals["sma7"]     = index > _sma(index, 7)
    signals["sma14"]    = index > _sma(index, 14)
    signals["sma30"]    = index > _sma(index, 30)
    signals["ema14"]    = index > _ema(index, 14)
    signals["ema21"]    = index > _ema(index, 21)
    signals["rsi40"]    = rsi14 > 40
    signals["rsi50"]    = rsi14 > 50
    signals["rsi60"]    = rsi14 > 60
    signals["macd_sig"] = macd_l > macd_s
    signals["macd_pos"] = macd_l > 0
    signals["bb_mid"]   = index > bb_mid
    signals["stoch50"]  = stoch_k > 50
    signals["willr50"]  = willr14 > -50
    signals["atr_low"]  = (atr7 < atr21)                  # volatility contracting
    signals["bull_div"] = div_signals["bullish"]
    signals["no_bear"]  = ~div_signals["bearish"]          # no bearish divergence

    return signals


# ── Trail-25 simulation (same as other backtests) ─────────────────────────────

def _trail25(price_series: pd.Series, reserve_series: pd.Series) -> dict:
    if len(price_series) == 0:
        return {"exit_reason": "NO_DATA", "pnl_pct": 0.0}
    ep = float(price_series.iloc[0])
    if ep <= 0 or math.isnan(ep):
        return {"exit_reason": "NO_DATA", "pnl_pct": 0.0}
    trail_high = ep
    trail_stop = ep * (1 - TRAIL_STOP)
    for i in range(len(price_series)):
        price = float(price_series.iloc[i])
        if price <= 0 or math.isnan(price):
            continue
        res = float(reserve_series.iloc[i]) if i < len(reserve_series) else 0.0
        if res > POOL_EXIT_MAX:
            return {"exit_reason": "POOL_EXIT", "pnl_pct": (price / ep - 1) * 100}
        if price > trail_high:
            trail_high = price
            trail_stop = price * (1 - TRAIL_STOP)
        if price <= trail_stop:
            return {"exit_reason": "TRAIL_STOP", "pnl_pct": (price / ep - 1) * 100}
    last = float(price_series.iloc[-1])
    return {"exit_reason": "STILL_OPEN", "pnl_pct": (last / ep - 1) * 100}


# ── Statistics ────────────────────────────────────────────────────────────────

def _stats(pnls: list[float]) -> dict:
    if not pnls:
        return {"n": 0, "win_rate": 0.0, "total": 0.0,
                "avg_win": 0.0, "avg_loss": 0.0, "sharpe": None, "median": 0.0}
    n      = len(pnls)
    wins   = [p for p in pnls if p > 0]
    losses = [p for p in pnls if p <= 0]
    mean   = sum(pnls) / n
    std    = math.sqrt(sum((p - mean) ** 2 for p in pnls) / max(n - 1, 1))
    sharpe = mean / std if std > 0 else None
    mid    = sorted(pnls)[n // 2]
    return {
        "n":        n,
        "win_rate": len(wins) / n * 100,
        "total":    sum(pnls),
        "avg_win":  sum(wins)   / len(wins)   if wins   else 0.0,
        "avg_loss": sum(losses) / len(losses) if losses else 0.0,
        "sharpe":   sharpe,
        "median":   mid,
    }


# ── Correlation analysis ──────────────────────────────────────────────────────

def correlation_analysis(prices: pd.DataFrame, index: pd.Series) -> None:
    """Spearman correlation of each subnet's daily returns vs the composite index."""
    idx_ret = index.pct_change().dropna()
    corrs   = []
    for nid in prices.columns:
        sub_ret = prices[nid].pct_change().dropna()
        common  = idx_ret.index.intersection(sub_ret.index)
        if len(common) < 60:
            continue
        a = idx_ret.loc[common].values
        b = sub_ret.loc[common].values
        # Spearman via rank correlation
        n   = len(a)
        ra  = np.argsort(np.argsort(a)).astype(float)
        rb  = np.argsort(np.argsort(b)).astype(float)
        cov = np.mean((ra - ra.mean()) * (rb - rb.mean()))
        std = np.std(ra, ddof=0) * np.std(rb, ddof=0)
        corrs.append(cov / std if std > 0 else 0.0)

    corrs.sort()
    n = len(corrs)
    print(f"\n{'═' * 70}")
    print("  CORRELATION: individual subnet returns vs composite index")
    print(f"{'═' * 70}")
    print(f"  Subnets analysed : {n}")
    print(f"  Median corr      : {corrs[n//2]:.3f}")
    print(f"  Mean corr        : {sum(corrs)/n:.3f}")
    print(f"  % with corr >0.3 : {sum(1 for c in corrs if c>0.3)/n*100:.1f}%")
    print(f"  % with corr >0.5 : {sum(1 for c in corrs if c>0.5)/n*100:.1f}%")
    print(f"  % with corr >0.7 : {sum(1 for c in corrs if c>0.7)/n*100:.1f}%")
    print(f"  Distribution     : p10={corrs[n//10]:.2f}  p25={corrs[n//4]:.2f}  "
          f"p50={corrs[n//2]:.2f}  p75={corrs[3*n//4]:.2f}  p90={corrs[9*n//10]:.2f}")
    print(f"{'═' * 70}")


# ── Main ──────────────────────────────────────────────────────────────────────

INDICATOR_META = [
    # (key,          display_label)
    ("sma7",      "Price > SMA(7)              "),
    ("sma14",     "Price > SMA(14)             "),
    ("sma30",     "Price > SMA(30)             "),
    ("ema14",     "Price > EMA(14)             "),
    ("ema21",     "Price > EMA(21)             "),
    ("rsi40",     "RSI(14) > 40                "),
    ("rsi50",     "RSI(14) > 50                "),
    ("rsi60",     "RSI(14) > 60                "),
    ("macd_sig",  "MACD > Signal (12,26,9)     "),
    ("macd_pos",  "MACD > 0 (12,26)            "),
    ("bb_mid",    "Price > BB midline (20d SMA)"),
    ("stoch50",   "Stoch(14) %K > 50           "),
    ("willr50",   "Williams %R(14) > -50       "),
    ("atr_low",   "ATR(7) < ATR(21) contracting"),
    ("bull_div",  "Bullish divergence (price↓ RSI↑)"),
    ("no_bear",   "No bearish divergence       "),
]


def run(
    db_host: str = "localhost",
    db_port: int = 5432,
    db_user: str = "tao",
    db_pass: str = "",
    db_name: str = "tao_fund",
) -> None:
    eng = create_engine(
        f"postgresql://{db_user}:{db_pass}@{db_host}:{db_port}/{db_name}",
        pool_pre_ping=True,
    )

    log.info("Loading prices, reserves, scores…")
    prices   = load_prices(eng)
    reserves = load_reserves(eng, prices.index)
    scores   = load_scores(eng)
    log.info("Prices: %d days × %d subnets", len(prices), len(prices.columns))

    # ── Build composite ecosystem index ───────────────────────────────────────
    log.info("Building composite ecosystem index…")
    index = build_index(prices)
    log.info("Index range: %.1f → %.1f  (%.1f× return over period)",
             index.iloc[0], index.iloc[-1], index.iloc[-1] / index.iloc[0])

    # ── Part 1: Correlation ────────────────────────────────────────────────────
    correlation_analysis(prices, index)

    # ── Build indicator signals ────────────────────────────────────────────────
    log.info("Computing technical indicators on ecosystem index…")
    macro_signals = build_macro_signals(index)

    # ── Build entry signals ────────────────────────────────────────────────────
    log.info("Building strategy entry signals…")
    entries_A, entries_N2 = build_buckets(scores, prices, reserves)
    entries_c1 = build_strategy_c1(prices, reserves)

    def extract(df, strat):
        return [
            {"date": date, "netuid": int(nid), "strategy": strat}
            for (date, nid), v in df.stack().items() if v
        ]

    signals = extract(entries_A, "A") + extract(entries_N2, "N2") + extract(entries_c1, "C1")
    log.info("Signals: A=%d  N2=%d  C1=%d  Total=%d",
             sum(1 for s in signals if s["strategy"] == "A"),
             sum(1 for s in signals if s["strategy"] == "N2"),
             sum(1 for s in signals if s["strategy"] == "C1"),
             len(signals))

    # ── Pre-simulate all trades (Trail-25) ────────────────────────────────────
    log.info("Simulating all %d trades…", len(signals))
    trade_rows: list[dict] = []

    for sig in signals:
        date   = sig["date"]
        netuid = sig["netuid"]
        if netuid not in prices.columns:
            continue
        price_s = prices[netuid].loc[date:].ffill().dropna()
        if len(price_s) < 2:
            continue
        res_s = (
            reserves[netuid].reindex(price_s.index, method="ffill").fillna(0)
            if netuid in reserves.columns
            else pd.Series(0.0, index=price_s.index)
        )
        result = _trail25(price_s, res_s)

        # Snapshot macro indicator state at entry date
        ind_state: dict[str, bool | None] = {}
        for key, _ in INDICATOR_META:
            if date in macro_signals.index:
                v = macro_signals.at[date, key]
                ind_state[key] = bool(v) if pd.notna(v) else None
            else:
                ind_state[key] = None

        row = {
            "date":        str(date.date()) if hasattr(date, "date") else str(date),
            "netuid":      netuid,
            "strategy":    sig["strategy"],
            "pnl_pct":     round(result["pnl_pct"], 2),
            "exit_reason": result["exit_reason"],
        }
        row.update(ind_state)
        trade_rows.append(row)

    log.info("Simulated %d trades.", len(trade_rows))

    # ── Part 2: Indicator gate comparison ─────────────────────────────────────

    strategies_to_test = [
        ("A",   [r for r in trade_rows if r["strategy"] == "A"]),
        ("N2",  [r for r in trade_rows if r["strategy"] == "N2"]),
        ("A+N2",[r for r in trade_rows if r["strategy"] in ("A","N2")]),
        ("C1",  [r for r in trade_rows if r["strategy"] == "C1"]),
        ("ALL", trade_rows),
    ]

    best_per_strat: dict[str, dict] = {}

    for strat_name, rows in strategies_to_test:
        if not rows:
            continue

        base_pnls = [r["pnl_pct"] for r in rows]
        base_s    = _stats(base_pnls)

        base_sh_s = f"{base_s['sharpe']:.3f}" if base_s["sharpe"] else "n/a"
        print(f"\n{'═' * 105}")
        print(f"  STRATEGY {strat_name}  —  {len(rows)} signals  "
              f"(baseline: WR={base_s['win_rate']:.1f}%  "
              f"total={base_s['total']:+.0f}%  "
              f"sharpe={base_sh_s})")
        print(f"{'═' * 105}")
        print(f"  {'Indicator':<35} {'Bull':>5} {'Bear':>5} {'null':>5} "
              f"{'Bull WR':>8} {'Bear WR':>8} "
              f"{'Bull PnL':>10} {'Bear PnL':>10} "
              f"{'Bull Sh':>8} {'Δ vs base':>10}")
        print("─" * 105)

        best_sharpe = base_s["sharpe"] or 0.0
        best_row    = None

        for key, label in INDICATOR_META:
            bull = [r for r in rows if r.get(key) is True]
            bear = [r for r in rows if r.get(key) is False]
            null = [r for r in rows if r.get(key) is None]

            if not bull:
                continue

            bs  = _stats([r["pnl_pct"] for r in bull])
            brs = _stats([r["pnl_pct"] for r in bear])

            bull_sh  = bs["sharpe"] or 0.0
            delta    = bs["total"] - base_s["total"]
            flag     = " ◀ BEST" if bull_sh > best_sharpe else ""
            if bull_sh > best_sharpe:
                best_sharpe = bull_sh
                best_row    = (key, label, bs, brs, len(bull), len(bear))

            bull_sh_s = f"{bs['sharpe']:.3f}" if bs["sharpe"] else "  n/a"
            print(
                f"  {label:<35} {len(bull):>5} {len(bear):>5} {len(null):>5}"
                f" {bs['win_rate']:>7.1f}% {brs['win_rate']:>7.1f}%"
                f" {bs['total']:>+10.0f} {brs['total']:>+10.0f}"
                f" {bull_sh_s:>8} {delta:>+10.0f}{flag}"
            )

        print("─" * 105)
        print(f"\n  Baseline (no filter): WR={base_s['win_rate']:.1f}%  "
              f"total={base_s['total']:+.0f}%  "
              f"avg_win={base_s['avg_win']:+.1f}%  "
              f"avg_loss={base_s['avg_loss']:+.1f}%  "
              f"sharpe={base_sh_s}")

        if best_row:
            key, label, bs, brs, nb, nbr = best_row
            best_per_strat[strat_name] = {
                "indicator": label.strip(), "key": key,
                "bull_stats": bs, "bear_stats": brs,
                "n_bull": nb, "n_bear": nbr,
                "base_stats": base_s,
            }
            bs_sh_s  = f"{bs['sharpe']:.3f}"  if bs["sharpe"]  else "n/a"
            brs_sh_s = f"{brs['sharpe']:.3f}" if brs["sharpe"] else "n/a"
            print(f"\n  Best indicator for {strat_name}: {label.strip()}")
            print(f"    Bullish trades: n={nb}  WR={bs['win_rate']:.1f}%  "
                  f"total={bs['total']:+.0f}%  "
                  f"avg_win={bs['avg_win']:+.1f}%  avg_loss={bs['avg_loss']:+.1f}%  "
                  f"sharpe={bs_sh_s}")
            print(f"    Bearish trades: n={nbr}  WR={brs['win_rate']:.1f}%  "
                  f"total={brs['total']:+.0f}%  "
                  f"avg_win={brs['avg_win']:+.1f}%  avg_loss={brs['avg_loss']:+.1f}%  "
                  f"sharpe={brs_sh_s}")

    # ── Summary table ──────────────────────────────────────────────────────────
    print(f"\n{'═' * 90}")
    print("  BEST INDICATOR PER STRATEGY — SUMMARY")
    print(f"{'═' * 90}")
    print(f"  {'Strategy':<8} {'Best indicator':<35} {'Bull n':>6} {'Bull WR':>8} "
          f"{'Bull PnL':>10} {'Bull Sh':>8} {'Base Sh':>8} {'ΔSharpe':>9}")
    print("─" * 90)
    for strat_name, info in best_per_strat.items():
        bs  = info["bull_stats"]
        bas = info["base_stats"]
        delta_sh = (bs["sharpe"] or 0) - (bas["sharpe"] or 0)
        bs_sh_s  = f"{bs['sharpe']:.3f}"  if bs["sharpe"]  else "  n/a"
        bas_sh_s = f"{bas['sharpe']:.3f}" if bas["sharpe"] else "  n/a"
        print(
            f"  {strat_name:<8} {info['indicator']:<35} {info['n_bull']:>6}"
            f" {bs['win_rate']:>7.1f}% {bs['total']:>+10.0f}"
            f" {bs_sh_s:>8} {bas_sh_s:>8} {delta_sh:>+9.3f}"
        )
    print(f"{'═' * 90}")

    # ── Index vs indicator visualisation (text) ────────────────────────────────
    print(f"\n── Ecosystem index monthly snapshot ────────────────────────────────")
    monthly = index.resample("ME").last()
    for dt, val in monthly.items():
        bar_len = min(int(val / 10), 50)
        print(f"  {dt.strftime('%Y-%m')}  {val:>8.1f}  {'█' * bar_len}")

    # ── Save CSV ───────────────────────────────────────────────────────────────
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    out_path = OUTPUT_DIR / "macro_filter_backtest.csv"
    pd.DataFrame(trade_rows).to_csv(out_path, index=False)
    log.info("Trade-level data saved to %s", out_path)

    # Save composite index
    idx_path = OUTPUT_DIR / "ecosystem_index.csv"
    index.to_csv(idx_path)
    log.info("Ecosystem index saved to %s", idx_path)


# ── CLI ───────────────────────────────────────────────────────────────────────

def main() -> None:
    parser = argparse.ArgumentParser(description="Test macro ecosystem indicators as entry gate")
    parser.add_argument("--db-host", default="localhost")
    parser.add_argument("--db-port", type=int, default=5432)
    parser.add_argument("--db-user", default="tao")
    parser.add_argument("--db-name", default="tao_fund")
    args = parser.parse_args()
    run(
        db_host=args.db_host, db_port=args.db_port,
        db_user=args.db_user,
        db_pass=os.environ.get("POSTGRES_PASSWORD", ""),
        db_name=args.db_name,
    )


if __name__ == "__main__":
    main()
