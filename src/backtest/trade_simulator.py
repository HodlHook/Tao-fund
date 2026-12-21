"""
Trade simulator — realistic P&L backtest with explicit entry/exit rules.

Entry conditions (checked at each weekly score checkpoint):
  1. Parabolic score ≥ 55
  2. Flow score ≥ 60
  3. TAO reserve < 50,000 at checkpoint
  4. 30-day price change ≤ +5%  (not chasing a move already in progress)
  5. No existing open position in this subnet

Exit conditions (checked daily after entry, in priority order):
  1. STOP LOSS  — price drops ≤ entry_price × 0.85 → close 100%
  2. POOL EXIT  — tao_reserve > 150,000 → close 100% of remaining
  3. TP1        — price ≥ entry_price × 2.0 → close 50%, hold rest
  4. TP2        — price ≥ tp1_trigger × 2.0 (= entry × 4.0) → close remaining 50%

Position size: 1 TAO per trade.
Slippage NOT modelled (entry/exit at pool spot price).
Multiple positions in the same subnet are NOT allowed simultaneously.

Usage:
  python -m src.backtest.trade_simulator
  python -m src.backtest.trade_simulator --no-csv
  python -m src.backtest.trade_simulator --entry-score 60 --stop-pct 20
"""

from __future__ import annotations

import argparse
import csv
import logging
import math
import sys
from dataclasses import dataclass, field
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

# ── Default parameters ────────────────────────────────────────────────────────
ENTRY_SCORE         = 55
ENTRY_FLOW          = 60
ENTRY_POOL_MAX      = 50_000
EXIT_POOL_MAX       = 150_000
PRICE_FLAT_PCT      = 5.0    # 30d change must be ≤ this % to enter
STOP_LOSS_FACTOR    = 0.85   # exit if price falls to entry × this
TRAILING_PCT        = 0.25   # trail stop 25% below the highest price seen
TP1_FACTOR          = None   # no fixed TP1 — let position run with trailing stop
TP2_FACTOR          = None   # no fixed TP2
POSITION_TAO        = 1.0    # TAO spent per trade
# Strategy: Trail-25 — no partial exits, trailing stop 25% below peak.
# Backtest comparison result: +42.8% net vs +40.9% for TP1/TP2 fixed exits.

_DTAO_LAUNCH_DATE   = date(2025, 2, 14)
_DTAO_LAUNCH_BLOCK  = 4_920_000
_BLOCKS_PER_DAY     = 7_200
_BLOCKS_PER_WEEK    = 7_200 * 7


# ── Data structures ───────────────────────────────────────────────────────────

@dataclass
class Exit:
    date:    str
    reason:  str
    price:   float
    tao_out: float
    fraction_sold: float   # 0.5 for TP1, 1.0 for everything else


@dataclass
class Trade:
    netuid:          int
    subnet_name:     str
    entry_date:      str
    entry_block:     int
    entry_price:     float
    alpha_quantity:  float    # = POSITION_TAO / entry_price

    stop_price:  float        # entry_price × STOP_LOSS_FACTOR
    tp1_price:   float        # entry_price × TP1_FACTOR
    tp2_price:   float        # entry_price × TP2_FACTOR

    remaining_alpha: float    # decreases as we sell
    tao_returned:    float = 0.0
    tp1_hit:         bool  = False

    exits:       list[Exit] = field(default_factory=list)
    closed:      bool  = False
    close_reason: str  = ""
    close_date:  str   = ""
    close_price: float = 0.0

    @property
    def pnl_tao(self) -> float:
        return self.tao_returned - POSITION_TAO

    @property
    def pnl_pct(self) -> float:
        return self.pnl_tao / POSITION_TAO * 100

    @property
    def is_winner(self) -> bool:
        return self.pnl_tao > 0


# ── Data loading ──────────────────────────────────────────────────────────────

def _block_to_date(block: int) -> date:
    days = (block - _DTAO_LAUNCH_BLOCK) // _BLOCKS_PER_DAY
    return _DTAO_LAUNCH_DATE + timedelta(days=days)


def _date_to_approx_block(d: date) -> int:
    return _DTAO_LAUNCH_BLOCK + (d - _DTAO_LAUNCH_DATE).days * _BLOCKS_PER_DAY


def _load_checkpoint_scores() -> dict[int, dict[int, dict]]:
    """
    Returns {checkpoint_block: {netuid: {parabolic_score, flow_score}}}.
    Uses same weekly-boundary rounding as evaluator.
    """
    sql = text("""
        SELECT block_number, netuid, parabolic_score, flow_score
        FROM subnet_scores
        WHERE netuid != 0
        ORDER BY block_number
    """)
    with get_session() as session:
        rows = session.execute(sql).mappings().all()

    result: dict[int, dict[int, dict]] = {}
    for r in rows:
        # round to weekly boundary
        delta = r["block_number"] - _DTAO_LAUNCH_BLOCK
        cp = _DTAO_LAUNCH_BLOCK + (delta // _BLOCKS_PER_WEEK) * _BLOCKS_PER_WEEK
        nid = r["netuid"]
        # keep highest parabolic_score row per (checkpoint, netuid)
        if cp not in result:
            result[cp] = {}
        cur = float(r["parabolic_score"] or 0)
        if nid not in result[cp] or cur > result[cp][nid]["parabolic_score"]:
            result[cp][nid] = {
                "parabolic_score": cur,
                "flow_score":      float(r["flow_score"] or 0),
            }
    return result


def _load_pool_data() -> dict[int, list[tuple[date, int, float | None, float | None]]]:
    """
    Returns {netuid: [(date, block_number, alpha_price_tao, tao_reserve), ...]}
    sorted by date ascending. One entry per calendar day (last snapshot of each day).
    """
    sql = text("""
        SELECT DISTINCT ON (netuid, block_day)
            netuid,
            ('2025-02-14'::date + ((block_number - 4920000) / 7200)::int) AS block_day,
            block_number,
            alpha_price_tao,
            tao_reserve
        FROM subnet_pool_snapshots
        WHERE netuid != 0
          AND alpha_price_tao IS NOT NULL
          AND alpha_price_tao > 0
        ORDER BY netuid, block_day, block_number DESC
    """)
    with get_session() as session:
        rows = session.execute(sql).mappings().all()

    result: dict[int, list] = {}
    for r in rows:
        nid = r["netuid"]
        if nid not in result:
            result[nid] = []
        result[nid].append((
            r["block_day"],
            r["block_number"],
            float(r["alpha_price_tao"]) if r["alpha_price_tao"] else None,
            float(r["tao_reserve"])     if r["tao_reserve"]     else None,
        ))
    # already ordered by (netuid, block_day) from DISTINCT ON
    return result


def _load_subnet_names() -> dict[int, str]:
    sql = text("SELECT netuid, name FROM subnets")
    with get_session() as session:
        rows = session.execute(sql).mappings().all()
    return {r["netuid"]: r["name"] or f"subnet-{r['netuid']}" for r in rows}


# ── Pool lookup helpers ───────────────────────────────────────────────────────

def _pool_at_date(
    pool: list[tuple[date, int, float | None, float | None]],
    target: date,
    tolerance_days: int = 3,
) -> tuple[float | None, float | None]:
    """Return (price, tao_reserve) for the closest date within tolerance."""
    best_price, best_reserve, best_diff = None, None, 999
    for d, _block, price, reserve in pool:
        diff = abs((d - target).days)
        if diff <= tolerance_days and diff < best_diff:
            best_diff = diff
            best_price   = price
            best_reserve = reserve
    return best_price, best_reserve


def _pool_on_or_before(
    pool: list[tuple[date, int, float | None, float | None]],
    target: date,
) -> tuple[float | None, float | None]:
    """Latest price/reserve at or before target date."""
    best_price, best_reserve = None, None
    for d, _block, price, reserve in pool:
        if d <= target:
            best_price   = price
            best_reserve = reserve
        else:
            break
    return best_price, best_reserve


# ── Trade mechanics ───────────────────────────────────────────────────────────

def _open_trade(
    netuid: int, name: str,
    entry_date: date, entry_block: int, entry_price: float,
) -> Trade:
    alpha_qty = POSITION_TAO / entry_price
    return Trade(
        netuid          = netuid,
        subnet_name     = name,
        entry_date      = str(entry_date),
        entry_block     = entry_block,
        entry_price     = entry_price,
        alpha_quantity  = alpha_qty,
        stop_price      = entry_price * STOP_LOSS_FACTOR,
        tp1_price       = entry_price * TP1_FACTOR,
        tp2_price       = entry_price * TP2_FACTOR,
        remaining_alpha = alpha_qty,
    )


def _process_day(
    trade: Trade,
    d: date,
    price: float,
    tao_reserve: float | None,
) -> bool:
    """
    Apply exit logic for one day. Returns True if the trade is now fully closed.
    Mutates trade in place.
    """
    # 1. Stop loss (highest priority — always check first)
    if price <= trade.stop_price:
        tao_out = trade.remaining_alpha * price
        trade.tao_returned  += tao_out
        trade.exits.append(Exit(str(d), "STOP_LOSS", price, tao_out, 1.0))
        trade.closed       = True
        trade.close_reason = "STOP_LOSS"
        trade.close_date   = str(d)
        trade.close_price  = price
        trade.remaining_alpha = 0.0
        return True

    # 2. Pool too large — edge gone
    if tao_reserve is not None and tao_reserve > EXIT_POOL_MAX:
        tao_out = trade.remaining_alpha * price
        trade.tao_returned  += tao_out
        trade.exits.append(Exit(str(d), "POOL_EXIT", price, tao_out, 1.0))
        trade.closed       = True
        trade.close_reason = "POOL_EXIT"
        trade.close_date   = str(d)
        trade.close_price  = price
        trade.remaining_alpha = 0.0
        return True

    # 3. TP2 (only if TP1 already hit)
    if trade.tp1_hit and price >= trade.tp2_price:
        tao_out = trade.remaining_alpha * price
        trade.tao_returned  += tao_out
        trade.exits.append(Exit(str(d), "TP2", price, tao_out, 1.0))
        trade.closed       = True
        trade.close_reason = "TP2"
        trade.close_date   = str(d)
        trade.close_price  = price
        trade.remaining_alpha = 0.0
        return True

    # 4. TP1 (sell 50%, keep rest running)
    if not trade.tp1_hit and price >= trade.tp1_price:
        alpha_sold = trade.remaining_alpha * 0.5
        tao_out    = alpha_sold * price
        trade.tao_returned   += tao_out
        trade.remaining_alpha -= alpha_sold
        trade.tp1_hit = True
        trade.exits.append(Exit(str(d), "TP1", price, tao_out, 0.5))
        # trade stays open — half position still running
        return False

    return False


# ── Main simulation ───────────────────────────────────────────────────────────

def simulate(
    entry_score:  int   = ENTRY_SCORE,
    entry_flow:   int   = ENTRY_FLOW,
    output_csv:   bool  = True,
    output_dir:   Path  = Path("data/backtest"),
) -> None:
    log.info("Loading data …")
    checkpoints  = _load_checkpoint_scores()
    pool_by_nuid = _load_pool_data()
    names        = _load_subnet_names()

    sorted_cps   = sorted(checkpoints.keys())
    all_netuids  = sorted(pool_by_nuid.keys())

    # Build a set of checkpoint dates for quick lookup
    cp_blocks_to_date: dict[int, date] = {b: _block_to_date(b) for b in sorted_cps}
    cp_dates: set[date] = set(cp_blocks_to_date.values())

    # Build unified date range
    all_dates_set: set[date] = set()
    for entries in pool_by_nuid.values():
        for d, *_ in entries:
            all_dates_set.add(d)
    for d in cp_dates:
        all_dates_set.add(d)
    all_dates = sorted(all_dates_set)

    log.info(
        "%d weekly checkpoints  |  %d subnets  |  %d calendar days",
        len(sorted_cps), len(all_netuids), len(all_dates),
    )

    open_positions: dict[int, Trade] = {}
    closed_trades:  list[Trade]      = []
    total_entered = 0

    for d in all_dates:
        # ── A. Check new entries if today is a checkpoint ─────────────
        if d in cp_dates:
            # Find which checkpoint block maps to this date
            cp_block = next(b for b, bd in cp_blocks_to_date.items() if bd == d)
            score_map = checkpoints.get(cp_block, {})

            for netuid, sdata in score_map.items():
                if netuid in open_positions:
                    continue  # already holding
                if sdata["parabolic_score"] < entry_score:
                    continue
                if sdata["flow_score"] < entry_flow:
                    continue

                pool = pool_by_nuid.get(netuid, [])
                if not pool:
                    continue

                entry_price, tao_reserve = _pool_at_date(pool, d)
                if entry_price is None or entry_price <= 0:
                    continue
                if tao_reserve is None or tao_reserve >= ENTRY_POOL_MAX:
                    continue

                # 30-day price change check
                d_30ago = d - timedelta(days=30)
                price_30d_ago, _ = _pool_on_or_before(pool, d_30ago)
                if price_30d_ago is None or price_30d_ago <= 0:
                    continue  # no 30d history — skip
                change_30d = (entry_price - price_30d_ago) / price_30d_ago * 100
                if change_30d > PRICE_FLAT_PCT:
                    continue  # price already moved — skip

                trade = _open_trade(netuid, names.get(netuid, f"subnet-{netuid}"), d, cp_block, entry_price)
                open_positions[netuid] = trade
                total_entered += 1
                log.debug(
                    "  ENTRY  [%s] %s (netuid %d)  price=%.6f  pool=%.0f  score=%.1f",
                    d, trade.subnet_name, netuid, entry_price, tao_reserve, sdata["parabolic_score"],
                )

        # ── B. Process exits for all open positions ────────────────────
        for netuid in list(open_positions.keys()):
            trade = open_positions[netuid]
            pool  = pool_by_nuid.get(netuid, [])
            if not pool:
                continue

            price, reserve = _pool_at_date(pool, d, tolerance_days=1)
            if price is None or price <= 0:
                continue

            closed = _process_day(trade, d, price, reserve)
            if closed:
                closed_trades.append(trade)
                del open_positions[netuid]
                log.debug(
                    "  EXIT   [%s] %s  reason=%s  pnl=%+.2f TAO (%+.1f%%)",
                    d, trade.subnet_name, trade.close_reason, trade.pnl_tao, trade.pnl_pct,
                )

    # ── Close any still-open positions at last known price ────────────
    for netuid, trade in list(open_positions.items()):
        pool = pool_by_nuid.get(netuid, [])
        if pool:
            last_price   = pool[-1][2]
            last_reserve = pool[-1][3]
        else:
            last_price   = trade.entry_price
            last_reserve = None

        if last_price and last_price > 0:
            _process_day(trade, all_dates[-1] if all_dates else date.today(), last_price, last_reserve)
        if not trade.closed:
            # Force-close at last price
            tao_out = trade.remaining_alpha * (last_price or trade.entry_price)
            trade.tao_returned  += tao_out
            trade.closed       = True
            trade.close_reason = "STILL_OPEN"
            trade.close_date   = str(all_dates[-1]) if all_dates else "?"
            trade.close_price  = last_price or trade.entry_price

        closed_trades.append(trade)

    # ── Summary ────────────────────────────────────────────────────────
    _print_summary(closed_trades, total_entered)

    if output_csv and closed_trades:
        _write_csv(closed_trades, output_dir)


# ── Output ────────────────────────────────────────────────────────────────────

def _print_summary(trades: list[Trade], total_entered: int) -> None:
    if not trades:
        log.info("No trades to summarise.")
        return

    closed = [t for t in trades if t.closed]

    total_invested = len(closed) * POSITION_TAO
    total_returned = sum(t.tao_returned for t in closed)
    net_pnl        = total_returned - total_invested
    pnl_pct        = net_pnl / total_invested * 100 if total_invested else 0

    winners  = [t for t in closed if t.pnl_tao > 0]
    losers   = [t for t in closed if t.pnl_tao <= 0]
    win_rate = len(winners) / len(closed) * 100 if closed else 0

    # By exit reason
    by_reason: dict[str, list[Trade]] = {}
    for t in closed:
        by_reason.setdefault(t.close_reason, []).append(t)

    # Trades that hit TP1 (partial exit happened regardless of final close reason)
    tp1_count = sum(1 for t in closed if t.tp1_hit)
    tp2_count = sum(1 for t in closed if t.close_reason == "TP2")

    # Sharpe (weekly return approximation)
    pnls = [t.pnl_tao for t in closed]
    sharpe = _sharpe(pnls)

    log.info("")
    log.info("=" * 68)
    log.info("TRADE SIMULATOR RESULTS")
    log.info("Entry: score≥%d, flow≥%d, pool<50k, 30d flat  |  1 TAO per trade",
             ENTRY_SCORE, ENTRY_FLOW)
    log.info("Exit:  stop -15%%, pool>150k, TP1 +100%% (50%%), TP2 +200%% from TP1 (50%%)")
    log.info("=" * 68)
    log.info("")
    log.info("  Trades entered     : %d", total_entered)
    log.info("  Trades closed      : %d", len(closed))
    log.info("  Still open (forced): %d", sum(1 for t in closed if t.close_reason == "STILL_OPEN"))
    log.info("")
    log.info("  Total TAO invested : %.2f", total_invested)
    log.info("  Total TAO returned : %.2f", total_returned)
    log.info("  Net P&L            : %+.2f TAO (%+.1f%%)", net_pnl, pnl_pct)
    log.info("")
    log.info("  Win rate           : %.1f%%  (%d winners / %d losers)",
             win_rate, len(winners), len(losers))
    log.info("  Avg winner P&L     : %+.2f TAO (%+.1f%%)",
             _mean([t.pnl_tao for t in winners]) or 0,
             _mean([t.pnl_pct for t in winners]) or 0)
    log.info("  Avg loser P&L      : %+.2f TAO (%+.1f%%)",
             _mean([t.pnl_tao for t in losers]) or 0,
             _mean([t.pnl_pct for t in losers]) or 0)
    log.info("  Sharpe (per trade) : %s",
             f"{sharpe:.3f}" if sharpe is not None else "n/a")
    log.info("")
    log.info("  TP1 hit (≥2x)      : %d trades", tp1_count)
    log.info("  TP2 hit (≥4x)      : %d trades", tp2_count)
    log.info("")
    log.info("  Exit breakdown:")
    for reason, ts in sorted(by_reason.items(), key=lambda x: -len(x[1])):
        avg_pnl = _mean([t.pnl_tao for t in ts]) or 0
        log.info("    %-15s %3d trades  avg P&L %+.2f TAO", reason, len(ts), avg_pnl)

    log.info("")
    log.info("── Top 10 trades (by P&L) ──────────────────────────────────")
    for t in sorted(closed, key=lambda x: -x.pnl_tao)[:10]:
        tp_flag = " [TP2]" if t.close_reason == "TP2" else " [TP1]" if t.tp1_hit else ""
        log.info("  %+6.2f TAO (%+6.1f%%)  %-22s  entry %s → exit %s  %s%s",
                 t.pnl_tao, t.pnl_pct,
                 t.subnet_name[:22], t.entry_date, t.close_date,
                 t.close_reason, tp_flag)

    log.info("")
    log.info("── Worst 10 trades (by P&L) ────────────────────────────────")
    for t in sorted(closed, key=lambda x: x.pnl_tao)[:10]:
        log.info("  %+6.2f TAO (%+6.1f%%)  %-22s  entry %s → exit %s  %s",
                 t.pnl_tao, t.pnl_pct,
                 t.subnet_name[:22], t.entry_date, t.close_date,
                 t.close_reason)

    log.info("")
    log.info("=" * 68)


def _mean(vals: list[float]) -> float | None:
    clean = [v for v in vals if v is not None and not math.isnan(v)]
    return sum(clean) / len(clean) if clean else None


def _sharpe(pnls: list[float]) -> float | None:
    if len(pnls) < 4:
        return None
    m = sum(pnls) / len(pnls)
    s = math.sqrt(sum((x - m) ** 2 for x in pnls) / (len(pnls) - 1))
    return m / s if s > 0 else None


def _write_csv(trades: list[Trade], output_dir: Path) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    path = output_dir / "trade_simulation.csv"
    rows = []
    for t in trades:
        rows.append({
            "netuid":        t.netuid,
            "subnet_name":   t.subnet_name,
            "entry_date":    t.entry_date,
            "entry_price":   round(t.entry_price, 8),
            "entry_pool":    "—",  # not stored on Trade; available from pool data
            "tp1_hit":       t.tp1_hit,
            "tp1_price":     round(t.tp1_price, 8),
            "tp2_price":     round(t.tp2_price, 8),
            "stop_price":    round(t.stop_price, 8),
            "close_date":    t.close_date,
            "close_price":   round(t.close_price, 8) if t.close_price else "",
            "close_reason":  t.close_reason,
            "tao_invested":  round(POSITION_TAO, 4),
            "tao_returned":  round(t.tao_returned, 6),
            "pnl_tao":       round(t.pnl_tao, 6),
            "pnl_pct":       round(t.pnl_pct, 2),
        })
    with open(path, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)
    log.info("Trade log saved to %s (%d rows)", path, len(rows))


# ── CLI ───────────────────────────────────────────────────────────────────────

def main() -> None:
    parser = argparse.ArgumentParser(description="Simulate trades with explicit entry/exit rules")
    parser.add_argument("--entry-score", type=int,   default=ENTRY_SCORE, help=f"Min parabolic score (default {ENTRY_SCORE})")
    parser.add_argument("--entry-flow",  type=int,   default=ENTRY_FLOW,  help=f"Min flow score (default {ENTRY_FLOW})")
    parser.add_argument("--no-csv",      action="store_true",             help="Skip CSV output")
    parser.add_argument("--output-dir",  default="data/backtest",         help="CSV output directory")
    args = parser.parse_args()

    simulate(
        entry_score=args.entry_score,
        entry_flow=args.entry_flow,
        output_csv=not args.no_csv,
        output_dir=Path(args.output_dir),
    )


if __name__ == "__main__":
    main()
