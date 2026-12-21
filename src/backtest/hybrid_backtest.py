"""
Hybrid Backtest — Two-bucket strategy with asymmetric position sizing.

Bucket A (Quality):   parabolic≥55, flow≥60, pool<50k, 30d flat → 1.0 TAO per trade
Bucket N2 (Momentum): parabolic≥50, flow≥60, pool<50k, no 30d gate, NOT passing A → 0.5 TAO per trade

Tests whether combining both buckets improves on running either alone.

Usage:
  python -m src.backtest.hybrid_backtest
  python -m src.backtest.hybrid_backtest --db-host localhost
"""

from __future__ import annotations

import argparse
import math
import sys
import logging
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
_BLOCKS_PER_WEEK   = 7_200 * 7
TRAIL_STOP         = 0.25
OUTPUT_DIR         = Path("data/backtest")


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
        WHERE netuid!=0 AND tao_reserve IS NOT NULL
        ORDER BY netuid, day, block_number DESC
    """, engine)
    df["day"] = pd.to_datetime(df["day"])
    piv = df.pivot(index="day", columns="netuid", values="tao_reserve").sort_index()
    return piv.reindex(idx, method="ffill")


def load_scores(engine) -> pd.DataFrame:
    df = pd.read_sql("""
        SELECT block_number, netuid, parabolic_score, flow_score
        FROM subnet_scores WHERE netuid!=0 ORDER BY block_number, netuid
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


# ── Signal building ───────────────────────────────────────────────────────────

def build_buckets(
    scores: pd.DataFrame,
    prices: pd.DataFrame,
    reserves: pd.DataFrame,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """
    Returns (entries_A, entries_N2).

    A  : parabolic≥55, flow≥60, pool<50k, 30d price ≤+5%
    N2 : parabolic≥50, flow≥60, pool<50k, NO 30d gate — minus any A signal
    """
    entries_A  = pd.DataFrame(False, index=prices.index, columns=prices.columns)
    entries_N2 = pd.DataFrame(False, index=prices.index, columns=prices.columns)

    for cp_date, group in scores.groupby("checkpoint_date"):
        if cp_date not in prices.index:
            continue
        for _, row in group.iterrows():
            nid  = row["netuid"]
            ps   = float(row["parabolic_score"] or 0)
            fs   = float(row["flow_score"] or 0)

            if nid not in prices.columns:
                continue
            px = prices[nid].get(cp_date)
            if px is None or pd.isna(px) or float(px) <= 0:
                continue

            # Pool filter
            reserve = None
            if nid in reserves.columns and cp_date in reserves.index:
                rv = reserves.at[cp_date, nid]
                reserve = float(rv) if pd.notna(rv) else None
            if reserve is not None and reserve >= 50_000:
                continue

            # 30d price change
            d_30ago = cp_date - pd.Timedelta(days=30)
            hist = prices[nid].dropna().loc[:d_30ago]
            if not hist.empty and float(hist.iloc[-1]) > 0:
                pct_30d = (float(px) - float(hist.iloc[-1])) / float(hist.iloc[-1]) * 100
            else:
                pct_30d = 0.0

            flat_30d = pct_30d <= 5.0
            is_A  = ps >= 55 and fs >= 60 and flat_30d
            is_E  = ps >= 50 and fs >= 60  # no flat gate

            if is_A:
                entries_A.loc[cp_date, nid] = True
            elif is_E:
                entries_N2.loc[cp_date, nid] = True

    n_a  = int(entries_A.sum().sum())
    n_n2 = int(entries_N2.sum().sum())
    log.info("Bucket A signals: %d | Bucket N2 signals: %d | Total: %d", n_a, n_n2, n_a + n_n2)
    return entries_A, entries_N2


# ── Portfolio runner ──────────────────────────────────────────────────────────

def _trade_stats(tr: pd.DataFrame, label: str, size_per_trade: float = 1.0) -> dict:
    n = len(tr)
    if n == 0:
        return {"label": label, "trades": 0}
    wins     = int((tr["PnL"] > 0).sum())
    gross_p  = tr[tr["PnL"] > 0]["PnL"].sum()
    gross_l  = abs(tr[tr["PnL"] < 0]["PnL"].sum())
    pf       = gross_p / gross_l if gross_l > 0 else float("inf")
    pnl      = tr["PnL"].sum()
    rets     = tr["Return"].dropna().values
    m, s     = rets.mean(), rets.std(ddof=1) if len(rets) > 1 else (rets.mean(), 0)
    sharpe   = (m / s) * math.sqrt(52) if s > 0 else None
    neg      = rets[rets < 0]
    sd_neg   = neg.std(ddof=1) if len(neg) > 1 else 0
    sortino  = (m / sd_neg) * math.sqrt(52) if sd_neg > 0 else None
    med_ret  = float(np.median(rets)) * 100
    top1_pnl = float(tr.nlargest(1, "PnL")["PnL"].sum())
    top1_pct = top1_pnl / pnl * 100 if pnl > 0 else 0
    tr2 = tr.copy()
    tr2["month"] = pd.to_datetime(tr2["Entry Timestamp"]).dt.to_period("M")
    monthly = tr2.groupby("month")["PnL"].sum()
    return {
        "label": label, "trades": n, "win_rate": wins/n*100,
        "total_pnl": pnl, "sharpe": sharpe, "sortino": sortino,
        "pf_ratio": pf, "median_ret": med_ret, "top1_pct": top1_pct,
        "pos_months": int((monthly > 0).sum()), "total_months": len(monthly),
    }


def run_portfolio(
    entries: pd.DataFrame,
    prices: pd.DataFrame,
    size_df: pd.DataFrame,
    label: str,
) -> dict:
    close = prices.ffill()
    pf = vbt.Portfolio.from_signals(
        close=close,
        entries=entries,
        exits=pd.DataFrame(False, index=close.index, columns=close.columns),
        sl_stop=TRAIL_STOP, sl_trail=True,
        init_cash=10_000,
        size=size_df,
        size_type="value",
        fees=0.001, freq="1D", call_seq="auto",
    )
    tr = pf.trades.records_readable
    return _trade_stats(tr, label)


# ── Walk-forward validation ───────────────────────────────────────────────────

def walk_forward(
    entries_A: pd.DataFrame,
    entries_N2: pd.DataFrame,
    prices: pd.DataFrame,
    size_A: float = 1.0,
    size_N2: float = 0.5,
    train_days: int = 180,
    test_days: int = 60,
    n_folds: int = 5,
) -> list[dict]:
    all_dates = prices.index
    results = []
    for fold in range(n_folds):
        test_start = all_dates[train_days + fold * test_days]
        test_end_idx = min(train_days + fold * test_days + test_days, len(all_dates) - 1)
        test_end = all_dates[test_end_idx]

        test_prices = prices.loc[test_start:test_end]
        if len(test_prices) < 5:
            continue

        t_A  = entries_A.loc[test_start:test_end]
        t_N2 = entries_N2.loc[test_start:test_end]

        entries_combined = t_A | t_N2
        size_df = pd.DataFrame(size_A, index=test_prices.index, columns=test_prices.columns)
        size_df = size_df.mask(t_N2, size_N2)

        r = run_portfolio(entries_combined, test_prices, size_df, f"Fold {fold+1}")
        r["fold"] = fold + 1
        r["test_start"] = str(test_start.date())
        r["test_end"]   = str(test_end.date())
        r["n_A"]  = int(t_A.sum().sum())
        r["n_N2"] = int(t_N2.sum().sum())
        results.append(r)
        log.info(
            "  Fold %d (%s→%s): A=%d N2=%d trades=%d sharpe=%s winrate=%s",
            fold+1, test_start.date(), test_end.date(),
            r["n_A"], r["n_N2"], r.get("trades", 0),
            f"{r['sharpe']:.3f}" if r.get("sharpe") else "n/a",
            f"{r['win_rate']:.1f}%" if r.get("win_rate") else "n/a",
        )
    return results


# ── Print helpers ─────────────────────────────────────────────────────────────

def _row(r: dict) -> str:
    if r.get("trades", 0) == 0:
        return f"  {r['label']:<35} {'— no trades —'}"
    sharpe_s  = f"{r['sharpe']:.3f}" if r.get("sharpe") else "n/a"
    sortino_s = f"{r['sortino']:.2f}" if r.get("sortino") else "n/a"
    pf_s = f"{r['pf_ratio']:.2f}" if r.get("pf_ratio") != float("inf") else "∞"
    flag = " ◀ STRONG" if r.get("sharpe") and r["sharpe"] >= 2.0 else (" ◁ good" if r.get("sharpe") and r["sharpe"] >= 1.4 else "")
    return (
        f"  {r['label']:<35} "
        f"{r['trades']:>5} {r['win_rate']:>6.1f}% "
        f"{r['total_pnl']:>8.2f} TAO  "
        f"Sharpe {sharpe_s}  Sortino {sortino_s}  "
        f"PF {pf_s}  Med {r['median_ret']:>+6.1f}%  "
        f"Top1 {r['top1_pct']:.1f}%  "
        f"{r['pos_months']}/{r['total_months']} mo"
        f"{flag}"
    )


def print_comparison(results: list[dict]) -> None:
    print("\n" + "═" * 115)
    print(f"{'HYBRID BACKTEST — A (1.0 TAO) + N2 (0.5 TAO) vs standalone buckets':^115}")
    print("═" * 115)
    for r in results:
        print(_row(r))
    print("═" * 115)


def print_wf(folds: list[dict]) -> None:
    if not folds:
        return
    print("\n── Walk-Forward Validation (Hybrid) ─────────────────────────────────────────")
    for f in folds:
        sharpe_s = f"{f['sharpe']:.3f}" if f.get("sharpe") else "n/a"
        wr_s     = f"{f['win_rate']:.1f}%" if f.get("win_rate") else "n/a"
        print(
            f"  Fold {f['fold']} ({f['test_start']} → {f['test_end']})  "
            f"A={f['n_A']:>3} N2={f['n_N2']:>3} trades  "
            f"Trades closed={f.get('trades',0):>3}  "
            f"Sharpe={sharpe_s}  WR={wr_s}  "
            f"P&L={f.get('total_pnl',0):>+.2f} TAO"
        )
    valid = [f for f in folds if f.get("sharpe") is not None]
    if valid:
        avg_sharpe = sum(f["sharpe"] for f in valid) / len(valid)
        avg_wr     = sum(f["win_rate"] for f in valid if f.get("win_rate")) / len(valid)
        avg_pnl    = sum(f.get("total_pnl", 0) for f in valid) / len(valid)
        print(f"\n  Walk-forward avg — Sharpe: {avg_sharpe:.3f}  WR: {avg_wr:.1f}%  P&L/fold: {avg_pnl:+.2f} TAO")
    print("─" * 80)


# ── Main ──────────────────────────────────────────────────────────────────────

def run(
    db_host="localhost", db_port=5432,
    db_user="tao", db_pass="", db_name="tao_fund",
    size_A: float = 1.0,
    size_N2: float = 0.5,
):
    eng = _engine(db_host, db_port, db_user, db_pass, db_name)

    log.info("Loading data…")
    prices   = load_prices(eng)
    reserves = load_reserves(eng, prices.index)
    scores   = load_scores(eng)
    log.info("Prices: %d days × %d subnets", len(prices), len(prices.columns))

    log.info("Building entry buckets…")
    entries_A, entries_N2 = build_buckets(scores, prices, reserves)

    entries_combined = entries_A | entries_N2
    size_uniform_A  = pd.DataFrame(size_A,  index=prices.index, columns=prices.columns)
    size_uniform_N2 = pd.DataFrame(size_N2, index=prices.index, columns=prices.columns)
    size_hybrid     = pd.DataFrame(size_A,  index=prices.index, columns=prices.columns)
    size_hybrid     = size_hybrid.mask(entries_N2, size_N2)

    log.info("Running portfolios…")
    results = [
        run_portfolio(entries_A,        prices, size_uniform_A,  f"A only       (1.0 TAO/trade)"),
        run_portfolio(entries_N2,       prices, size_uniform_N2, f"N2 only      (0.5 TAO/trade)"),
        run_portfolio(entries_N2,       prices, size_uniform_A,  f"N2 only      (1.0 TAO/trade, equal size test)"),
        run_portfolio(entries_combined, prices, size_hybrid,     f"Hybrid A+N2  (A=1.0, N2=0.5)"),
        run_portfolio(entries_combined, prices, size_uniform_A,  f"Hybrid A+N2  (both 1.0, equal size)"),
    ]
    print_comparison(results)

    # Per-bucket breakdown inside the hybrid
    log.info("Analysing per-bucket contribution inside hybrid…")
    close = prices.ffill()
    pf_hybrid = vbt.Portfolio.from_signals(
        close=close,
        entries=entries_combined,
        exits=pd.DataFrame(False, index=close.index, columns=close.columns),
        sl_stop=TRAIL_STOP, sl_trail=True,
        init_cash=10_000, size=size_hybrid, size_type="value",
        fees=0.001, freq="1D", call_seq="auto",
    )
    tr_all = pf_hybrid.trades.records_readable.copy()
    if len(tr_all) > 0:
        # Tag each trade as A or N2 by (entry_date, column)
        a_set  = set(zip(entries_A.stack()[entries_A.stack()].index.get_level_values(0),
                         entries_A.stack()[entries_A.stack()].index.get_level_values(1)))
        n2_set = set(zip(entries_N2.stack()[entries_N2.stack()].index.get_level_values(0),
                         entries_N2.stack()[entries_N2.stack()].index.get_level_values(1)))

        def _tag(row):
            try:
                et = pd.Timestamp(row["Entry Timestamp"]).normalize()
                nid = int(row["Column"])
                if (et, nid) in a_set:  return "A"
                if (et, nid) in n2_set: return "N2"
            except Exception:
                pass
            return "?"

        tr_all["bucket"] = tr_all.apply(_tag, axis=1)

        print("\n── Per-bucket breakdown inside Hybrid portfolio ─────────────────────────────")
        for bucket in ["A", "N2"]:
            sub = tr_all[tr_all["bucket"] == bucket]
            if len(sub) == 0:
                print(f"  {bucket}: no trades tagged")
                continue
            stats = _trade_stats(sub, bucket)
            print(_row(stats))
        print("─" * 80)

        # Monthly hybrid P&L
        tr_all["month"] = pd.to_datetime(tr_all["Entry Timestamp"]).dt.to_period("M")
        monthly = tr_all.groupby("month")["PnL"].sum()
        print("\n── Monthly P&L (Hybrid) ─────────────────────────────────────────────────────")
        for month, pnl in monthly.items():
            bar = "█" * min(int(abs(pnl) / 2), 30)
            color = "+" if pnl >= 0 else "-"
            print(f"  {month}  {color}{abs(pnl):>7.2f} TAO  {color}{bar}")
        pos_mo = int((monthly > 0).sum())
        print(f"\n  Positive months: {pos_mo}/{len(monthly)}")
        print("─" * 80)

    log.info("Running walk-forward validation (5 folds)…")
    wf_folds = walk_forward(entries_A, entries_N2, prices, size_A=size_A, size_N2=size_N2)
    print_wf(wf_folds)

    # Save
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    out = pd.DataFrame([r for r in results if r.get("trades", 0) > 0])
    out.to_csv(OUTPUT_DIR / "hybrid_backtest_results.csv", index=False)
    log.info("Saved to data/backtest/hybrid_backtest_results.csv")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--db-host", default="localhost")
    parser.add_argument("--db-port", type=int, default=5432)
    parser.add_argument("--db-user", default="tao")
    parser.add_argument("--db-name", default="tao_fund")
    parser.add_argument("--size-a",  type=float, default=1.0, help="TAO per A trade")
    parser.add_argument("--size-n2", type=float, default=0.5, help="TAO per N2 trade")
    args = parser.parse_args()
    import os
    run(
        db_host=args.db_host, db_port=args.db_port,
        db_user=args.db_user, db_pass=os.environ.get("POSTGRES_PASSWORD", ""),
        db_name=args.db_name, size_A=args.size_a, size_N2=args.size_n2,
    )


if __name__ == "__main__":
    main()
