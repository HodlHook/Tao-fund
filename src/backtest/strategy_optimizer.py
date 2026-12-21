"""
Strategy optimizer — compare multiple exit strategies on the same entry signals.

Runs the same 105 trades (same entry conditions) through different exit configurations
and produces a side-by-side comparison table.

Strategies tested:
  A  Current      — TP1 at 2x (50%), TP2 at 4x (50%), fixed stop -15%
  B  Breakeven    — same as A but stop moves to entry price after TP1 hits
  C  Trail-20     — no partials, trailing stop 20% below peak, initial stop -15%
  D  Trail-25     — no partials, trailing stop 25% below peak, initial stop -15%
  E  Trail-30     — no partials, trailing stop 30% below peak, initial stop -15%
  F  No-TP1       — no TP1, hold full position until TP2 (4x), stop, or pool exit
  G  Pure-signal  — no fixed TPs, exit only on stop -15% or pool > 150k

Usage:
  python -m src.backtest.strategy_optimizer
"""

from __future__ import annotations

import logging
import math
import sys
from dataclasses import dataclass, field
from datetime import date, timedelta

from sqlalchemy import text
from src.db.connection import get_session

log = logging.getLogger(__name__)
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
    stream=sys.stdout,
)

# ── Entry parameters (fixed across all strategies) ────────────────────────────
ENTRY_SCORE     = 55
ENTRY_FLOW      = 60
ENTRY_POOL_MAX  = 50_000
PRICE_FLAT_PCT  = 5.0
EXIT_POOL_MAX   = 150_000
POSITION_TAO    = 1.0

_DTAO_LAUNCH_DATE  = date(2025, 2, 14)
_DTAO_LAUNCH_BLOCK = 4_920_000
_BLOCKS_PER_DAY    = 7_200
_BLOCKS_PER_WEEK   = 7_200 * 7


# ── Strategy definition ───────────────────────────────────────────────────────

@dataclass
class Strategy:
    name:                str
    label:               str          # short display name
    stop_loss_pct:       float        # e.g. 0.15 = -15% initial stop
    tp1_multiple:        float | None  # exit 50% at this × entry. None = no TP1
    tp2_multiple:        float | None  # exit remaining at this ×. None = no TP2
    trailing_pct:        float | None  # trail stop X% below peak. None = fixed stop
    breakeven_after_tp1: bool = False  # slide stop to entry price after TP1


STRATEGIES: list[Strategy] = [
    Strategy("current",     "A  Current (TP1@2x, TP2@4x, stop-15%)",    0.15, 2.0, 4.0, None,  False),
    Strategy("breakeven",   "B  Breakeven stop after TP1",               0.15, 2.0, 4.0, None,  True),
    Strategy("trail_20",    "C  Trail-20 (no partials, trail 20%)",       0.15, None, None, 0.20, False),
    Strategy("trail_25",    "D  Trail-25 (no partials, trail 25%)",       0.15, None, None, 0.25, False),
    Strategy("trail_30",    "E  Trail-30 (no partials, trail 30%)",       0.15, None, None, 0.30, False),
    Strategy("no_tp1",      "F  No-TP1  (full position to TP2 @ 4x)",    0.15, None, 4.0,  None, False),
    Strategy("pure_signal", "G  Pure-signal (stop + pool only)",          0.15, None, None, None, False),
]


# ── Trade state ───────────────────────────────────────────────────────────────

@dataclass
class Trade:
    netuid:       int
    entry_date:   str
    entry_price:  float
    alpha_qty:    float           # POSITION_TAO / entry_price

    # Strategy params
    trail_pct:           float | None
    tp1_price:           float | None
    tp2_price:           float | None
    breakeven_after_tp1: bool

    # Dynamic state
    current_stop:    float        # starts at entry_price × (1 - stop_loss_pct)
    peak_price:      float        # tracks high-water mark
    remaining_alpha: float        # starts at alpha_qty
    tao_returned:    float = 0.0
    tp1_hit:         bool  = False

    # Results
    closed:       bool  = False
    close_reason: str   = ""
    close_date:   str   = ""
    close_price:  float = 0.0

    @property
    def pnl_tao(self):  return self.tao_returned - POSITION_TAO
    @property
    def pnl_pct(self):  return self.pnl_tao / POSITION_TAO * 100
    @property
    def is_winner(self): return self.pnl_tao > 0


def _process_day(t: Trade, d: date, price: float, tao_reserve: float | None) -> bool:
    """Apply exit logic. Returns True if fully closed."""

    # 1. Update peak & trailing stop
    if price > t.peak_price:
        t.peak_price = price
    if t.trail_pct is not None:
        new_trail = t.peak_price * (1.0 - t.trail_pct)
        t.current_stop = max(t.current_stop, new_trail)

    # 2. Stop loss (highest priority)
    if price <= t.current_stop:
        tao_out = t.remaining_alpha * price
        t.tao_returned   += tao_out
        t.remaining_alpha = 0.0
        t.closed          = True
        t.close_reason    = "STOP"
        t.close_date      = str(d)
        t.close_price     = price
        return True

    # 3. Pool exit
    if tao_reserve is not None and tao_reserve > EXIT_POOL_MAX:
        tao_out = t.remaining_alpha * price
        t.tao_returned   += tao_out
        t.remaining_alpha = 0.0
        t.closed          = True
        t.close_reason    = "POOL"
        t.close_date      = str(d)
        t.close_price     = price
        return True

    # 4. TP2 (only if TP1 hit, or if this strategy has TP2 without TP1)
    if t.tp2_price is not None and (t.tp1_hit or t.tp1_price is None) and price >= t.tp2_price:
        tao_out = t.remaining_alpha * price
        t.tao_returned   += tao_out
        t.remaining_alpha = 0.0
        t.closed          = True
        t.close_reason    = "TP2"
        t.close_date      = str(d)
        t.close_price     = price
        return True

    # 5. TP1 (sell 50%, keep running)
    if t.tp1_price is not None and not t.tp1_hit and price >= t.tp1_price:
        alpha_sold = t.remaining_alpha * 0.5
        tao_out    = alpha_sold * price
        t.tao_returned   += tao_out
        t.remaining_alpha -= alpha_sold
        t.tp1_hit = True
        # Optionally slide stop to breakeven
        if t.breakeven_after_tp1:
            t.current_stop = max(t.current_stop, t.entry_price)

    return False


# ── Data loading (identical to trade_simulator) ───────────────────────────────

def _block_to_date(block: int) -> date:
    return _DTAO_LAUNCH_DATE + timedelta(days=(block - _DTAO_LAUNCH_BLOCK) // _BLOCKS_PER_DAY)


def _load_checkpoint_scores() -> dict[int, dict[int, dict]]:
    sql = text("SELECT block_number, netuid, parabolic_score, flow_score FROM subnet_scores WHERE netuid != 0 ORDER BY block_number")
    with get_session() as session:
        rows = session.execute(sql).mappings().all()
    result: dict[int, dict[int, dict]] = {}
    for r in rows:
        delta = r["block_number"] - _DTAO_LAUNCH_BLOCK
        cp = _DTAO_LAUNCH_BLOCK + (delta // _BLOCKS_PER_WEEK) * _BLOCKS_PER_WEEK
        nid = r["netuid"]
        cur = float(r["parabolic_score"] or 0)
        if cp not in result: result[cp] = {}
        if nid not in result[cp] or cur > result[cp][nid]["parabolic_score"]:
            result[cp][nid] = {"parabolic_score": cur, "flow_score": float(r["flow_score"] or 0)}
    return result


def _load_pool_data() -> dict[int, list[tuple[date, float | None, float | None]]]:
    sql = text("""
        SELECT DISTINCT ON (netuid, block_day)
            netuid,
            ('2025-02-14'::date + ((block_number - 4920000) / 7200)::int) AS block_day,
            alpha_price_tao, tao_reserve
        FROM subnet_pool_snapshots
        WHERE netuid != 0 AND alpha_price_tao IS NOT NULL AND alpha_price_tao > 0
        ORDER BY netuid, block_day, block_number DESC
    """)
    with get_session() as session:
        rows = session.execute(sql).mappings().all()
    result: dict[int, list] = {}
    for r in rows:
        nid = r["netuid"]
        if nid not in result: result[nid] = []
        result[nid].append((
            r["block_day"],
            float(r["alpha_price_tao"]) if r["alpha_price_tao"] else None,
            float(r["tao_reserve"])     if r["tao_reserve"]     else None,
        ))
    return result


def _pool_near(pool, target: date, tol=3):
    best_p, best_r, best_d = None, None, 999
    for d, p, r in pool:
        diff = abs((d - target).days)
        if diff <= tol and diff < best_d:
            best_d, best_p, best_r = diff, p, r
    return best_p, best_r


def _pool_on_or_before(pool, target: date):
    p, r = None, None
    for d, price, reserve in pool:
        if d <= target: p, r = price, reserve
        else: break
    return p, r


# ── Simulation ────────────────────────────────────────────────────────────────

@dataclass
class StratResult:
    strategy:      Strategy
    n_trades:      int
    n_winners:     int
    n_losers:      int
    tao_in:        float
    tao_out:       float
    net_pnl:       float
    pnl_pct:       float
    avg_winner:    float
    avg_loser:     float
    n_stop:        int
    n_pool:        int
    n_tp1:         int
    n_tp2:         int
    n_still_open:  int
    best_pnl:      float
    worst_pnl:     float


def _run_strategy(
    strategy:    Strategy,
    checkpoints: dict[int, dict[int, dict]],
    pool_data:   dict[int, list],
    all_dates:   list[date],
    cp_blocks_to_date: dict[int, date],
    cp_dates:    set[date],
) -> tuple[StratResult, list[Trade]]:

    open_pos: dict[int, Trade] = {}
    closed:   list[Trade]      = []

    for d in all_dates:
        # Check entries at checkpoint dates
        if d in cp_dates:
            cp_block = next(b for b, bd in cp_blocks_to_date.items() if bd == d)
            for nid, sdata in checkpoints.get(cp_block, {}).items():
                if nid in open_pos: continue
                if sdata["parabolic_score"] < ENTRY_SCORE: continue
                if sdata["flow_score"]      < ENTRY_FLOW:  continue

                pool = pool_data.get(nid, [])
                ep, er = _pool_near(pool, d)
                if ep is None or ep <= 0:                     continue
                if er is None or er >= ENTRY_POOL_MAX:        continue

                p30, _ = _pool_on_or_before(pool, d - timedelta(days=30))
                if p30 is None or p30 <= 0:                   continue
                if (ep - p30) / p30 * 100 > PRICE_FLAT_PCT:  continue

                open_pos[nid] = Trade(
                    netuid       = nid,
                    entry_date   = str(d),
                    entry_price  = ep,
                    alpha_qty    = POSITION_TAO / ep,
                    trail_pct    = strategy.trailing_pct,
                    tp1_price    = ep * strategy.tp1_multiple  if strategy.tp1_multiple else None,
                    tp2_price    = ep * strategy.tp2_multiple  if strategy.tp2_multiple else None,
                    breakeven_after_tp1 = strategy.breakeven_after_tp1,
                    current_stop = ep * (1.0 - strategy.stop_loss_pct),
                    peak_price   = ep,
                    remaining_alpha = POSITION_TAO / ep,
                )

        # Check exits
        for nid in list(open_pos.keys()):
            t = open_pos[nid]
            pool = pool_data.get(nid, [])
            price, reserve = _pool_near(pool, d, tol=1)
            if price is None or price <= 0: continue
            done = _process_day(t, d, price, reserve)
            if done:
                closed.append(t)
                del open_pos[nid]

    # Force-close remaining at last known price
    for nid, t in list(open_pos.items()):
        pool = pool_data.get(nid, [])
        if pool:
            lp, lr = pool[-1][1], pool[-1][2]
        else:
            lp, lr = t.entry_price, None
        if lp and lp > 0:
            _process_day(t, all_dates[-1], lp, lr)
        if not t.closed:
            tao_out = t.remaining_alpha * (lp or t.entry_price)
            t.tao_returned   += tao_out
            t.closed          = True
            t.close_reason    = "STILL_OPEN"
            t.close_date      = str(all_dates[-1])
            t.close_price     = lp or t.entry_price
        closed.append(t)

    # Aggregate
    n_trades   = len(closed)
    n_winners  = sum(1 for t in closed if t.pnl_tao > 0)
    tao_in     = n_trades * POSITION_TAO
    tao_out    = sum(t.tao_returned for t in closed)
    net_pnl    = tao_out - tao_in
    winners    = [t for t in closed if t.pnl_tao > 0]
    losers     = [t for t in closed if t.pnl_tao <= 0]

    return StratResult(
        strategy     = strategy,
        n_trades     = n_trades,
        n_winners    = n_winners,
        n_losers     = len(losers),
        tao_in       = tao_in,
        tao_out      = tao_out,
        net_pnl      = net_pnl,
        pnl_pct      = net_pnl / tao_in * 100 if tao_in else 0,
        avg_winner   = _mean([t.pnl_tao for t in winners]) or 0,
        avg_loser    = _mean([t.pnl_tao for t in losers])  or 0,
        n_stop       = sum(1 for t in closed if t.close_reason == "STOP"),
        n_pool       = sum(1 for t in closed if t.close_reason == "POOL"),
        n_tp1        = sum(1 for t in closed if t.tp1_hit),
        n_tp2        = sum(1 for t in closed if t.close_reason == "TP2"),
        n_still_open = sum(1 for t in closed if t.close_reason == "STILL_OPEN"),
        best_pnl     = max((t.pnl_tao for t in closed), default=0),
        worst_pnl    = min((t.pnl_tao for t in closed), default=0),
    ), closed


def _mean(vals):
    clean = [v for v in vals if v is not None and not math.isnan(v)]
    return sum(clean) / len(clean) if clean else None


# ── Entry point ───────────────────────────────────────────────────────────────

def main() -> None:
    log.info("Loading data …")
    checkpoints = _load_checkpoint_scores()
    pool_data   = _load_pool_data()

    sorted_cps = sorted(checkpoints.keys())
    cp_blocks_to_date = {b: _block_to_date(b) for b in sorted_cps}
    cp_dates = set(cp_blocks_to_date.values())

    all_dates_set: set[date] = set()
    for entries in pool_data.values():
        for d, *_ in entries:
            all_dates_set.add(d)
    all_dates = sorted(all_dates_set | cp_dates)

    log.info("%d checkpoints, %d dates, %d subnets", len(sorted_cps), len(all_dates), len(pool_data))

    results: list[StratResult] = []
    for strat in STRATEGIES:
        log.info("Running strategy: %s …", strat.name)
        result, _ = _run_strategy(strat, checkpoints, pool_data, all_dates, cp_blocks_to_date, cp_dates)
        results.append(result)

    # ── Print comparison table ─────────────────────────────────────────
    log.info("")
    log.info("=" * 110)
    log.info("STRATEGY COMPARISON  —  same %d entry signals, 1 TAO per trade", results[0].n_trades)
    log.info("=" * 110)
    log.info("")

    # Header
    log.info("  %-42s %6s %5s %7s %8s %8s %7s %7s %5s %5s %5s",
             "Strategy", "Trades", "Win%", "Net TAO", "Net P&L%",
             "AvgWin", "AvgLoss", "Best", "Stop", "TP2", "Open")
    log.info("  " + "-" * 107)

    # Sort by net P&L descending
    for r in sorted(results, key=lambda x: -x.net_pnl):
        log.info(
            "  %-42s %6d %4.0f%% %+7.2f %+7.1f%%  %+6.2f  %+6.2f %+6.2f %5d %4d %5d",
            r.strategy.label,
            r.n_trades,
            r.n_winners / r.n_trades * 100 if r.n_trades else 0,
            r.net_pnl,
            r.pnl_pct,
            r.avg_winner,
            r.avg_loser,
            r.best_pnl,
            r.n_stop,
            r.n_tp2,
            r.n_still_open,
        )

    log.info("")
    log.info("  Columns: Net TAO = total profit in TAO across all trades")
    log.info("           Net P%%  = (total returned - total invested) / total invested")
    log.info("           AvgWin/AvgLoss = average P&L on winning/losing trades")
    log.info("           Best   = single best trade P&L in TAO")
    log.info("           Stop   = # stopped out | TP2 = # reached 4x+ | Open = # still open")
    log.info("=" * 110)


if __name__ == "__main__":
    main()
