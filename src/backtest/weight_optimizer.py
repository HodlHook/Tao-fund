"""
Weight optimizer — grid search over Flow / Liquidity / Quality tier weights.

Uses pre-computed component scores from subnet_scores (populated by runner.py)
so we never re-run the full scoring pipeline for each candidate.

For each (flow_w, liq_w, qual_w) triple that sums to 1.0:
  1. Recompute parabolic = flow_w*flow_score + liq_w*liq_score + qual_w*qual_score
  2. Rank subnets at each weekly checkpoint
  3. Compute top-N 7d/30d/60d forward returns
  4. Evaluate annualised Sharpe (30d), mean return, hit rate

Train / validation split
  - Train  : first TRAIN_SPLIT fraction of weekly checkpoints (for exploration)
  - Validate: remaining checkpoints (for final weight selection)
  - Optimal weights are chosen on the VALIDATION set to avoid in-sample overfitting

Usage:
  # Full grid search, print top-10 combos + save CSV
  python -m src.backtest.weight_optimizer

  # Quick run: 10% steps (fewer combos, faster)
  python -m src.backtest.weight_optimizer --step 10

  # Custom top-N and train split
  python -m src.backtest.weight_optimizer --top-n 5 --train-split 0.6

  # No CSV output
  python -m src.backtest.weight_optimizer --no-csv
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
_PARABOLIC_THRESHOLD = 1.0   # 100% gain = "parabolic"
TRAIN_SPLIT = 0.70


# ── Data loading ───────────────────────────────────────────────────────────────

def _to_checkpoint_block(block: int) -> int:
    """Round a block down to the nearest weekly checkpoint boundary."""
    delta = block - _DTAO_LAUNCH_BLOCK
    return _DTAO_LAUNCH_BLOCK + (delta // _BLOCKS_PER_WEEK) * _BLOCKS_PER_WEEK


def _load_component_scores() -> list[dict]:
    """
    Load all historical component scores from subnet_scores.
    Returns list of {checkpoint_block, netuid, flow_score, liq_score, qual_score}.
    Deduplicates: keeps the highest parabolic_score row per (checkpoint, netuid).
    """
    sql = text("""
        SELECT
            block_number,
            netuid,
            flow_score,
            liquidity_score AS liq_score,
            quality_score   AS qual_score
        FROM subnet_scores
        WHERE netuid != 0
        ORDER BY block_number, netuid, parabolic_score DESC
    """)
    with get_session() as session:
        rows = session.execute(sql).mappings().all()

    # Group to weekly checkpoints, keep best row per (checkpoint, netuid)
    best: dict[tuple[int, int], dict] = {}
    for r in rows:
        cp  = _to_checkpoint_block(r["block_number"])
        nid = r["netuid"]
        key = (cp, nid)
        cur_score = float(r["flow_score"] or 0) + float(r["liq_score"] or 0) + float(r["qual_score"] or 0)
        prev      = best.get(key)
        prev_score = (float(prev["flow_score"] or 0) + float(prev["liq_score"] or 0) + float(prev["qual_score"] or 0)) if prev else -1
        if prev is None or cur_score > prev_score:
            best[key] = {
                "checkpoint_block": cp,
                "netuid":     nid,
                "flow_score": float(r["flow_score"] or 0),
                "liq_score":  float(r["liq_score"]  or 0),
                "qual_score": float(r["qual_score"]  or 0),
            }
    return list(best.values())


def _load_prices(netuids: list[int], blocks: list[int]) -> dict[tuple[int, int], float]:
    """
    Fetch alpha_price_tao for each (netuid, target_block).
    Uses closest snapshot at-or-before each target block (3-day tolerance).
    """
    if not netuids or not blocks:
        return {}
    sql = text("""
        SELECT DISTINCT ON (netuid, target_block)
            p.netuid,
            t.target_block,
            p.alpha_price_tao AS price
        FROM (SELECT UNNEST(CAST(:netuids AS smallint[])) AS netuid) n
        CROSS JOIN (SELECT UNNEST(CAST(:blocks AS bigint[])) AS target_block) t
        JOIN subnet_pool_snapshots p
          ON p.netuid        = n.netuid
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
            "window":  _BLOCKS_PER_DAY * 3,
        }).mappings().all()
    return {(r["netuid"], r["target_block"]): float(r["price"]) for r in rows}


# ── Maths helpers ──────────────────────────────────────────────────────────────

def _mean(vals: list[float]) -> float | None:
    clean = [v for v in vals if v is not None and not math.isnan(v)]
    return sum(clean) / len(clean) if clean else None


def _sharpe(returns: list[float | None], periods_per_year: int = 52) -> float | None:
    """Annualised Sharpe assuming weekly rebalancing."""
    clean = [v for v in returns if v is not None and not math.isnan(v)]
    if len(clean) < 4:
        return None
    m = sum(clean) / len(clean)
    s = math.sqrt(sum((x - m) ** 2 for x in clean) / (len(clean) - 1))
    return ((m / 100) / (s / 100)) * math.sqrt(periods_per_year) if s > 0 else None


# ── Grid search ────────────────────────────────────────────────────────────────

def _generate_weight_grid(step_pct: int, min_pct: int = 10) -> list[tuple[float, float, float]]:
    """
    All (flow_w, liq_w, qual_w) triples where:
      - Each weight >= min_pct %
      - All three are multiples of step_pct
      - Sum == 100 %
    """
    combos = []
    for f in range(min_pct, 101 - 2 * min_pct + 1, step_pct):
        for l in range(min_pct, 101 - f - min_pct + 1, step_pct):
            q = 100 - f - l
            if q >= min_pct and q % step_pct == 0:
                combos.append((f / 100, l / 100, q / 100))
    return combos


def _evaluate_weights(
    by_checkpoint: dict[int, list[dict]],
    price_map: dict[tuple[int, int], float],
    checkpoints: list[int],
    flow_w: float,
    liq_w: float,
    qual_w: float,
    top_n: int,
    forward_windows: tuple[int, ...] = (7, 30, 60),
) -> dict:
    """
    For a given weight triple, compute parabolic scores, rank subnets at each
    checkpoint, and return aggregated performance metrics.
    """
    per_window_returns: dict[int, list[float | None]] = {fw: [] for fw in forward_windows}

    for cp in checkpoints:
        rows = by_checkpoint.get(cp, [])
        if not rows:
            continue

        # Recompute parabolic score with candidate weights
        scored = [
            (flow_w * r["flow_score"] + liq_w * r["liq_score"] + qual_w * r["qual_score"], r["netuid"])
            for r in rows
        ]
        scored.sort(reverse=True)
        top_netuids = [nid for _, nid in scored[:top_n]]

        for nid in top_netuids:
            entry_price = price_map.get((nid, cp))
            if entry_price is None or entry_price <= 0:
                continue
            for fw in forward_windows:
                exit_block = cp + fw * _BLOCKS_PER_DAY
                exit_price = price_map.get((nid, exit_block))
                if exit_price is not None and exit_price > 0:
                    ret = (exit_price / entry_price - 1) * 100
                    per_window_returns[fw].append(ret)

    result: dict = {"flow_w": flow_w, "liq_w": liq_w, "qual_w": qual_w}
    for fw in forward_windows:
        rets = per_window_returns[fw]
        mean = _mean(rets)
        sharpe = _sharpe(rets)
        hit = (
            sum(1 for r in rets if r >= _PARABOLIC_THRESHOLD * 100) / len(rets)
            if rets else None
        )
        result[f"mean_{fw}d"]   = round(mean,   2) if mean   is not None else None
        result[f"sharpe_{fw}d"] = round(sharpe, 3) if sharpe is not None else None
        result[f"hit_{fw}d"]    = round(hit,    3) if hit    is not None else None
        result[f"n_{fw}d"]      = len(rets)
    return result


# ── Main ───────────────────────────────────────────────────────────────────────

def optimize(
    step_pct: int = 5,
    top_n: int = 10,
    train_split: float = TRAIN_SPLIT,
    forward_windows: tuple[int, ...] = (7, 30, 60),
    output_csv: bool = True,
    output_dir: Path = Path("data/backtest"),
    show_top_k: int = 10,
) -> None:
    log.info("Loading component scores from subnet_scores …")
    score_rows = _load_component_scores()
    if not score_rows:
        log.error("No data in subnet_scores. Run src.backtest.runner first.")
        sys.exit(1)

    checkpoints = sorted({r["checkpoint_block"] for r in score_rows})
    all_netuids  = sorted({r["netuid"] for r in score_rows})
    log.info("%d weekly checkpoints, %d subnets", len(checkpoints), len(all_netuids))

    # Train / validation split
    split_idx      = max(1, int(len(checkpoints) * train_split))
    train_cps      = checkpoints[:split_idx]
    val_cps        = checkpoints[split_idx:]
    # Leave room at the end for the longest forward window
    max_fwd_days   = max(forward_windows)
    # checkpoints with enough future price data
    cutoff_block   = max(checkpoints) - max_fwd_days * _BLOCKS_PER_DAY
    val_cps_usable = [c for c in val_cps if c <= cutoff_block]

    log.info(
        "Train: %d checkpoints (%s → %s)",
        len(train_cps),
        _block_to_date(train_cps[0]),
        _block_to_date(train_cps[-1]),
    )
    log.info(
        "Validate: %d usable checkpoints (%s → %s)",
        len(val_cps_usable),
        _block_to_date(val_cps_usable[0])  if val_cps_usable else "—",
        _block_to_date(val_cps_usable[-1]) if val_cps_usable else "—",
    )

    if len(val_cps_usable) < 4:
        log.warning(
            "Only %d usable validation checkpoints — results may be noisy. "
            "Consider lowering --train-split.",
            len(val_cps_usable),
        )

    # Fetch prices for all needed blocks
    price_blocks: set[int] = set(checkpoints)
    for b in checkpoints:
        for fw in forward_windows:
            price_blocks.add(b + fw * _BLOCKS_PER_DAY)
    log.info(
        "Fetching prices for %d netuids × %d block anchors …",
        len(all_netuids), len(price_blocks),
    )
    price_map = _load_prices(all_netuids, sorted(price_blocks))
    log.info("Got %d price observations", len(price_map))

    # Index scores by checkpoint
    by_checkpoint: dict[int, list[dict]] = {}
    for r in score_rows:
        by_checkpoint.setdefault(r["checkpoint_block"], []).append(r)

    # Grid search
    weight_grid = _generate_weight_grid(step_pct)
    log.info("Grid search: %d weight combinations (step=%d%%) …", len(weight_grid), step_pct)

    train_results: list[dict] = []
    val_results:   list[dict] = []

    for i, (fw, lw, qw) in enumerate(weight_grid):
        if (i + 1) % 20 == 0:
            log.info("  %d/%d …", i + 1, len(weight_grid))

        train_r = _evaluate_weights(
            by_checkpoint, price_map, train_cps, fw, lw, qw, top_n, forward_windows
        )
        val_r = _evaluate_weights(
            by_checkpoint, price_map, val_cps_usable, fw, lw, qw, top_n, forward_windows
        )
        train_r["split"] = "train"
        val_r["split"]   = "val"
        train_results.append(train_r)
        val_results.append(val_r)

    # Sort validation results by 30d Sharpe descending
    val_sorted = sorted(
        val_results,
        key=lambda r: r.get("sharpe_30d") or -999,
        reverse=True,
    )
    train_sorted = sorted(
        train_results,
        key=lambda r: r.get("sharpe_30d") or -999,
        reverse=True,
    )

    # ── Print results ──────────────────────────────────────────────────────────
    log.info("\n%s", "=" * 72)
    log.info("WEIGHT OPTIMIZER RESULTS  (top-%d strategy, step=%d%%)", top_n, step_pct)
    log.info("Ranked by 30d Sharpe on VALIDATION set")
    log.info("=" * 72)

    _print_table(val_sorted[:show_top_k], "VALIDATION", forward_windows)
    log.info("")
    _print_table(train_sorted[:show_top_k], "TRAIN (for reference)", forward_windows)

    best = val_sorted[0]
    current = next(
        (r for r in val_results if abs(r["flow_w"] - 0.40) < 0.01
         and abs(r["liq_w"] - 0.35) < 0.01), None
    )

    log.info("\n%s", "─" * 72)
    log.info("RECOMMENDATION (best validation Sharpe):")
    log.info(
        "  Flow=%.0f%%  Liquidity=%.0f%%  Quality=%.0f%%",
        best["flow_w"] * 100, best["liq_w"] * 100, best["qual_w"] * 100,
    )
    log.info(
        "  Sharpe 30d: %.3f  │  Mean 30d: %+.1f%%  │  Hit rate: %.1f%%",
        best.get("sharpe_30d") or 0,
        best.get("mean_30d")   or 0,
        (best.get("hit_30d") or 0) * 100,
    )
    if current:
        log.info("")
        log.info("CURRENT WEIGHTS (40/35/25) on validation:")
        log.info(
            "  Sharpe 30d: %.3f  │  Mean 30d: %+.1f%%  │  Hit rate: %.1f%%",
            current.get("sharpe_30d") or 0,
            current.get("mean_30d")   or 0,
            (current.get("hit_30d") or 0) * 100,
        )
    log.info("%s\n", "─" * 72)

    # ── CSV output ─────────────────────────────────────────────────────────────
    if output_csv:
        output_dir.mkdir(parents=True, exist_ok=True)
        all_results = train_results + val_results
        csv_path = output_dir / "weight_grid_search.csv"
        fieldnames = list(all_results[0].keys())
        with open(csv_path, "w", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(all_results)
        log.info("Full grid results saved to %s (%d rows)", csv_path, len(all_results))


def _block_to_date(block: int) -> str:
    days = (block - _DTAO_LAUNCH_BLOCK) // _BLOCKS_PER_DAY
    return str(_DTAO_LAUNCH_DATE + timedelta(days=days))


def _print_table(results: list[dict], label: str, forward_windows: tuple[int, ...]) -> None:
    log.info("")
    log.info("── Top combos [%s] ──", label)
    log.info(
        "  %-6s %-6s %-6s  %8s  %8s  %8s  %8s  %8s",
        "Flow%", "Liq%", "Qual%",
        "Sh-7d", "Sh-30d", "Sh-60d",
        "Mn-30d%", "Hit-30d",
    )
    for r in results:
        log.info(
            "  %-6.0f %-6.0f %-6.0f  %8s  %8s  %8s  %8s  %8s",
            r["flow_w"] * 100,
            r["liq_w"]  * 100,
            r["qual_w"] * 100,
            f"{r.get('sharpe_7d')  or 0:.3f}",
            f"{r.get('sharpe_30d') or 0:.3f}",
            f"{r.get('sharpe_60d') or 0:.3f}",
            f"{r.get('mean_30d')   or 0:+.1f}",
            f"{(r.get('hit_30d') or 0)*100:.1f}%",
        )


# ── CLI ────────────────────────────────────────────────────────────────────────

def main() -> None:
    parser = argparse.ArgumentParser(description="Grid search over scoring tier weights")
    parser.add_argument("--step",        type=int,   default=5,    help="Weight step %% (default: 5)")
    parser.add_argument("--top-n",       type=int,   default=10,   help="Top-N subnets (default: 10)")
    parser.add_argument("--train-split", type=float, default=0.70, help="Train fraction (default: 0.70)")
    parser.add_argument("--show-top",    type=int,   default=10,   help="Rows to print (default: 10)")
    parser.add_argument("--no-csv",      action="store_true",      help="Skip CSV output")
    parser.add_argument("--output-dir",  default="data/backtest",  help="CSV output directory")
    args = parser.parse_args()

    optimize(
        step_pct=args.step,
        top_n=args.top_n,
        train_split=args.train_split,
        output_csv=not args.no_csv,
        output_dir=Path(args.output_dir),
        show_top_k=args.show_top,
    )


if __name__ == "__main__":
    main()
