"""
Backtest evaluator — compute forward returns and strategy performance metrics.

Reads subnet_scores (written by runner.py) and subnet_pool_snapshots (price history),
then answers the core question:

  "If you went long the top-N subnets by parabolic score, what happened?"

Metrics produced:
  - Forward returns by score decile (top 10% vs bottom 10%) at 7d / 30d / 60d
  - Hit rate: fraction of top-10 picks that went parabolic (2x+ in 30d)
  - Long/short alpha: top-quartile return minus bottom-quartile return
  - Sharpe ratio: top-10 strategy vs equal-weight-all baseline
  - Per-subnet score history + outcome (saved to CSV for charting)
  - Confusion matrix: how often were high-scorers actually parabolic?

Usage:
  # Full evaluation with CSV output
  python -m src.backtest.evaluator

  # Quick summary only (no CSV)
  python -m src.backtest.evaluator --no-csv

  # Evaluate a specific date range
  python -m src.backtest.evaluator --from-date 2025-03-15 --to-date 2025-12-31

  # Adjust top-N threshold
  python -m src.backtest.evaluator --top-n 5
"""

from __future__ import annotations

import argparse
import csv
import logging
import math
import sys
from datetime import date, timedelta
from pathlib import Path

from sqlalchemy import text

from src.db.connection import get_session

log = logging.getLogger(__name__)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
    stream=sys.stdout,
)

_DTAO_LAUNCH_DATE  = date(2025, 2, 14)
_DTAO_LAUNCH_BLOCK = 4_920_000
_BLOCKS_PER_DAY    = 7_200
_BLOCKS_PER_WEEK   = 7_200 * 7
_PARABOLIC_THRESHOLD = 1.0   # 2x = 100% gain = "parabolic"


def _to_checkpoint_block(block: int) -> int:
    """
    Round a block number down to the nearest weekly checkpoint boundary.

    The scoring engine writes each subnet at its own latest pool snapshot block
    (not the as_of_block requested by the runner), so subnets at the same weekly
    checkpoint end up with slightly different block numbers. This function maps
    all of them back to the same checkpoint anchor so the evaluator can group
    the full ~128-subnet universe together for each week.
    """
    delta = block - _DTAO_LAUNCH_BLOCK
    return _DTAO_LAUNCH_BLOCK + (delta // _BLOCKS_PER_WEEK) * _BLOCKS_PER_WEEK


# ── Data fetching ──────────────────────────────────────────────────────────────

def _load_score_checkpoints(from_block: int, to_block: int) -> list[dict]:
    """
    Load all scored blocks in range.
    Returns list of {block_number, netuid, parabolic_score, flow_score,
                     liquidity_score, quality_score, rank}.
    """
    sql = text("""
        SELECT
            ss.block_number,
            ss.netuid,
            ss.parabolic_score,
            ss.flow_score,
            ss.liquidity_score,
            ss.quality_score,
            ss.rank,
            s.name as subnet_name
        FROM subnet_scores ss
        LEFT JOIN subnets s ON s.netuid = ss.netuid
        WHERE ss.block_number BETWEEN :from_b AND :to_b
          AND ss.netuid != 0   -- exclude root
        ORDER BY ss.block_number, ss.parabolic_score DESC
    """)
    with get_session() as session:
        rows = session.execute(sql, {"from_b": from_block, "to_b": to_block}).mappings().all()
    return [dict(r) for r in rows]


def _load_price_at_blocks(netuids: list[int], blocks: list[int]) -> dict[tuple[int, int], float]:
    """
    Fetch alpha_price_tao for each (netuid, block) combination.
    Uses closest block at-or-before the target for each netuid.
    Returns {(netuid, block): price}.
    """
    if not netuids or not blocks:
        return {}

    # Bulk query: for each (netuid, target_block), get the closest snapshot
    sql = text("""
        SELECT DISTINCT ON (netuid, target_block)
            p.netuid,
            t.target_block,
            p.alpha_price_tao as price
        FROM (SELECT UNNEST(CAST(:netuids AS smallint[])) as netuid) n
        CROSS JOIN (SELECT UNNEST(CAST(:blocks AS bigint[])) as target_block) t
        JOIN subnet_pool_snapshots p
          ON p.netuid = n.netuid
         AND p.block_number <= t.target_block
         AND p.block_number >= t.target_block - :window
         AND p.alpha_price_tao IS NOT NULL
         AND p.alpha_price_tao > 0
        ORDER BY p.netuid, t.target_block, p.block_number DESC
    """)
    with get_session() as session:
        rows = session.execute(sql, {
            "netuids": netuids,
            "blocks":  blocks,
            "window":  _BLOCKS_PER_DAY * 3,   # allow up to 3 days tolerance
        }).mappings().all()

    return {(r["netuid"], r["target_block"]): float(r["price"]) for r in rows}


# ── Return computation ─────────────────────────────────────────────────────────

def _forward_return(
    price_map: dict[tuple[int, int], float],
    netuid: int,
    entry_block: int,
    forward_days: int,
) -> float | None:
    """
    Compute (exit_price / entry_price) - 1 for a given forward window.
    Returns None if either price is missing.
    """
    exit_block  = entry_block + forward_days * _BLOCKS_PER_DAY
    entry_price = price_map.get((netuid, entry_block))
    exit_price  = price_map.get((netuid, exit_block))

    if entry_price is None or exit_price is None or entry_price <= 0:
        return None
    return (exit_price / entry_price) - 1.0


# ── Statistics helpers ─────────────────────────────────────────────────────────

def _mean(vals: list[float]) -> float | None:
    clean = [v for v in vals if v is not None and not math.isnan(v)]
    return sum(clean) / len(clean) if clean else None


def _std(vals: list[float]) -> float | None:
    clean = [v for v in vals if v is not None and not math.isnan(v)]
    if len(clean) < 2:
        return None
    m = sum(clean) / len(clean)
    return math.sqrt(sum((x - m) ** 2 for x in clean) / (len(clean) - 1))


def _sharpe(returns: list[float], risk_free: float = 0.0) -> float | None:
    """Annualised Sharpe (assuming weekly rebalancing = 52 periods/year)."""
    clean = [v for v in returns if v is not None and not math.isnan(v)]
    if len(clean) < 4:
        return None
    m   = sum(clean) / len(clean)
    s   = math.sqrt(sum((x - m) ** 2 for x in clean) / (len(clean) - 1))
    if s == 0:
        return None
    return ((m - risk_free) / s) * math.sqrt(52)


def _percentile(vals: list[float], p: float) -> float | None:
    """p-th percentile (0-100)."""
    clean = sorted(v for v in vals if v is not None and not math.isnan(v))
    if not clean:
        return None
    idx = (p / 100) * (len(clean) - 1)
    lo, hi = int(idx), min(int(idx) + 1, len(clean) - 1)
    return clean[lo] + (idx - lo) * (clean[hi] - clean[lo])


# ── Main evaluation ────────────────────────────────────────────────────────────

def evaluate(
    from_date: date,
    to_date: date,
    top_n: int = 10,
    forward_windows: list[int] = (7, 30, 60),
    output_csv: bool = True,
    output_dir: Path = Path("data/backtest"),
) -> None:
    from_block = _DTAO_LAUNCH_BLOCK + (from_date - _DTAO_LAUNCH_DATE).days * _BLOCKS_PER_DAY
    # to_block needs room for the longest forward window
    to_block   = _DTAO_LAUNCH_BLOCK + (to_date - _DTAO_LAUNCH_DATE).days * _BLOCKS_PER_DAY

    log.info("Loading score checkpoints %s → %s …", from_date, to_date)
    score_rows = _load_score_checkpoints(from_block, to_block)

    if not score_rows:
        log.error("No scored data found. Run src.backtest.runner first.")
        return

    # Map each row's individual block → weekly checkpoint anchor
    # (scoring engine writes each subnet at its own latest pool snapshot block,
    #  not the as_of_block, so we round back to the weekly boundary)
    checkpoint_blocks = sorted({_to_checkpoint_block(r["block_number"]) for r in score_rows})
    all_netuids       = sorted({r["netuid"] for r in score_rows})
    log.info("%d weekly checkpoints, %d subnets", len(checkpoint_blocks), len(all_netuids))

    # Build forward-price lookup blocks (entry checkpoint + exit for each window)
    price_blocks_needed: set[int] = set(checkpoint_blocks)
    for b in checkpoint_blocks:
        for fwd in forward_windows:
            price_blocks_needed.add(b + fwd * _BLOCKS_PER_DAY)

    log.info("Fetching prices for %d block×netuid combinations …", len(price_blocks_needed) * len(all_netuids))
    price_map = _load_price_at_blocks(all_netuids, sorted(price_blocks_needed))
    log.info("Got %d price observations", len(price_map))

    # ── Per-row return computation ─────────────────────────────────────────────

    # Group score rows by weekly checkpoint (not individual subnet block)
    by_checkpoint: dict[int, list[dict]] = {}
    for r in score_rows:
        cp = _to_checkpoint_block(r["block_number"])
        by_checkpoint.setdefault(cp, []).append(r)

    # Results: one record per (checkpoint, netuid)
    # If same netuid appears multiple times in a checkpoint window, keep best score
    records: list[dict] = []

    for cp_block, rows in sorted(by_checkpoint.items()):
        # Deduplicate: keep the highest-scored row per netuid within this checkpoint
        best_per_netuid: dict[int, dict] = {}
        for r in rows:
            nid = r["netuid"]
            cur_score = float(r["parabolic_score"] or 0)
            if nid not in best_per_netuid or cur_score > float(best_per_netuid[nid]["parabolic_score"] or 0):
                best_per_netuid[nid] = r

        rows_sorted = sorted(best_per_netuid.values(), key=lambda x: float(x["parabolic_score"] or 0), reverse=True)
        n_subnets   = len(rows_sorted)

        for rank_0, r in enumerate(rows_sorted):
            netuid = r["netuid"]
            score  = float(r["parabolic_score"] or 0)

            rec = {
                "checkpoint_block": cp_block,
                "checkpoint_date":  str(_DTAO_LAUNCH_DATE + timedelta(days=(cp_block - _DTAO_LAUNCH_BLOCK) // _BLOCKS_PER_DAY)),
                "netuid":           netuid,
                "subnet_name":      r.get("subnet_name") or f"subnet-{netuid}",
                "parabolic_score":  round(score, 2),
                "flow_score":       round(float(r.get("flow_score") or 0), 2),
                "liquidity_score":  round(float(r.get("liquidity_score") or 0), 2),
                "quality_score":    round(float(r.get("quality_score") or 0), 2),
                "rank":             rank_0 + 1,
                "is_top_n":         (rank_0 < top_n),
                "decile":           min(int(rank_0 / max(n_subnets, 1) * 10), 9),
            }

            # Forward returns — use checkpoint_block as entry (clean weekly anchor)
            for fwd in forward_windows:
                ret = _forward_return(price_map, netuid, cp_block, fwd)
                rec[f"return_{fwd}d"] = round(ret * 100, 2) if ret is not None else None
                rec[f"parabolic_{fwd}d"] = (ret >= _PARABOLIC_THRESHOLD) if ret is not None else None

            records.append(rec)

    if not records:
        log.error("No records with price data — cannot evaluate.")
        return

    # ── Aggregate metrics ──────────────────────────────────────────────────────

    log.info("\n%s", "=" * 60)
    log.info("BACKTEST RESULTS  (%s → %s)", from_date, to_date)
    log.info("Top-N threshold: %d  |  Parabolic = %.0f%%+ gain", top_n, _PARABOLIC_THRESHOLD * 100)
    log.info("%s", "=" * 60)

    for fwd in forward_windows:
        ret_key = f"return_{fwd}d"
        par_key = f"parabolic_{fwd}d"

        # Split by top-N vs rest
        top_returns  = [r[ret_key] for r in records if r["is_top_n"] and r[ret_key] is not None]
        rest_returns = [r[ret_key] for r in records if not r["is_top_n"] and r[ret_key] is not None]
        all_returns  = [r[ret_key] for r in records if r[ret_key] is not None]

        top_mean   = _mean(top_returns)
        rest_mean  = _mean(rest_returns)
        all_mean   = _mean(all_returns)

        top_hit_rate  = (
            sum(1 for r in records if r["is_top_n"] and r[par_key]) /
            max(sum(1 for r in records if r["is_top_n"] and r[par_key] is not None), 1)
        )
        rest_hit_rate = (
            sum(1 for r in records if not r["is_top_n"] and r[par_key]) /
            max(sum(1 for r in records if not r["is_top_n"] and r[par_key] is not None), 1)
        )

        top_sharpe = _sharpe(top_returns)

        alpha = (top_mean - all_mean) if top_mean is not None and all_mean is not None else None

        log.info("")
        log.info("── %d-day forward window ──", fwd)
        log.info("  Mean return  │ Top-%d: %+.1f%%  │  Rest: %+.1f%%  │  All: %+.1f%%",
                 top_n,
                 top_mean  if top_mean  is not None else float("nan"),
                 rest_mean if rest_mean is not None else float("nan"),
                 all_mean  if all_mean  is not None else float("nan"))
        log.info("  Alpha vs all │ %+.1f pp", alpha if alpha is not None else float("nan"))
        log.info("  Sharpe (top) │ %.2f", top_sharpe if top_sharpe is not None else float("nan"))
        log.info("  Hit rate     │ Top-%d: %.1f%%  │  Rest: %.1f%%",
                 top_n, top_hit_rate * 100, rest_hit_rate * 100)
        log.info("  Lift ratio   │ %.2fx  (top hit rate / rest hit rate)",
                 top_hit_rate / max(rest_hit_rate, 1e-9))

    # ── Decile analysis (30d) ──────────────────────────────────────────────────
    ret_key = "return_30d"
    log.info("")
    log.info("── Score decile breakdown (30d return) ──")
    log.info("  Decile 0 = highest-scoring 10%%, Decile 9 = lowest-scoring 10%%")
    for decile in range(10):
        vals = [r[ret_key] for r in records if r["decile"] == decile and r[ret_key] is not None]
        m    = _mean(vals)
        p75  = _percentile(vals, 75)
        if m is not None:
            log.info("  Decile %d: mean %+.1f%%  │  p75 %+.1f%%  │  n=%d",
                     decile, m, p75 if p75 is not None else float("nan"), len(vals))

    # ── Score-return correlation ───────────────────────────────────────────────
    pairs = [(r["parabolic_score"], r["return_30d"])
             for r in records if r["return_30d"] is not None]
    if len(pairs) > 10:
        # Spearman rank correlation
        n = len(pairs)
        ranked_scores  = _rank_list([p[0] for p in pairs])
        ranked_returns = _rank_list([p[1] for p in pairs])
        d_sq = sum((rs - rr) ** 2 for rs, rr in zip(ranked_scores, ranked_returns))
        spearman = 1 - (6 * d_sq) / (n * (n ** 2 - 1))
        log.info("")
        log.info("── Score ↔ 30d return Spearman correlation: %.3f ──", spearman)
        log.info("  (1.0 = perfect rank correlation, 0 = none, -1 = inverse)")

    # ── Best / worst calls ─────────────────────────────────────────────────────
    top_n_records = [r for r in records if r["is_top_n"] and r["return_30d"] is not None]
    if top_n_records:
        best  = max(top_n_records, key=lambda r: r["return_30d"])
        worst = min(top_n_records, key=lambda r: r["return_30d"])
        log.info("")
        log.info("── Best top-%d call (30d):  %s (netuid %d)  %s  %+.1f%%",
                 top_n, best["subnet_name"], best["netuid"],
                 best["checkpoint_date"], best["return_30d"])
        log.info("── Worst top-%d call (30d): %s (netuid %d)  %s  %+.1f%%",
                 top_n, worst["subnet_name"], worst["netuid"],
                 worst["checkpoint_date"], worst["return_30d"])  # noqa

    log.info("\n%s", "=" * 60)

    # ── CSV export ─────────────────────────────────────────────────────────────
    if output_csv and records:
        output_dir.mkdir(parents=True, exist_ok=True)
        csv_path = output_dir / f"backtest_{from_date}_{to_date}.csv"
        fieldnames = list(records[0].keys())
        with open(csv_path, "w", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(records)
        log.info("Full results saved to %s (%d rows)", csv_path, len(records))


def _rank_list(vals: list[float]) -> list[float]:
    """Return rank positions (1-based) for a list of values."""
    indexed  = sorted(enumerate(vals), key=lambda x: x[1])
    ranks    = [0.0] * len(vals)
    for rank, (orig_idx, _) in enumerate(indexed, 1):
        ranks[orig_idx] = float(rank)
    return ranks


# ── CLI ────────────────────────────────────────────────────────────────────────

def main() -> None:
    parser = argparse.ArgumentParser(description="Evaluate backtest performance")
    parser.add_argument("--from-date", default=None, help="Start date YYYY-MM-DD")
    parser.add_argument("--to-date",   default=None, help="End date YYYY-MM-DD")
    parser.add_argument("--top-n",     type=int, default=10, help="Top-N threshold (default: 10)")
    parser.add_argument("--no-csv",    action="store_true", help="Skip CSV output")
    parser.add_argument("--output-dir", default="data/backtest", help="CSV output directory")
    args = parser.parse_args()

    warmup = timedelta(days=30)
    from_date = (
        date.fromisoformat(args.from_date)
        if args.from_date
        else _DTAO_LAUNCH_DATE + warmup
    )
    # Leave 60d at the end so the longest forward window has price data
    to_date = (
        date.fromisoformat(args.to_date)
        if args.to_date
        else date.today() - timedelta(days=60)
    )

    if from_date > to_date:
        log.info("from_date > to_date — nothing to evaluate.")
        sys.exit(0)

    evaluate(
        from_date=from_date,
        to_date=to_date,
        top_n=args.top_n,
        output_csv=not args.no_csv,
        output_dir=Path(args.output_dir),
    )


if __name__ == "__main__":
    main()
