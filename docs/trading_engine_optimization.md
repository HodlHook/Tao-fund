# Trading Engine Optimization Notes

Last updated: 2026-04-30

This document records the current state of the trading-engine optimization work so future changes can be compared against a fixed baseline.

## Snapshot Files

- `data/backtest/engine_optimization_snapshot_2026-04-29.md`
  Main before/after snapshot, including corrected pre-promotion baseline and promoted engine metrics.

- `data/backtest/promotion_guard_robust_v1.json`
  Machine-readable pass/fail promotion report.

- `data/backtest/n2_filter_lab.csv`
  N2 entry-filter experiment results.

- `data/backtest/c1_derisk_lab.csv`
  C1 cap/take-profit experiment results.

## Corrected Pre-Promotion Baseline

This was the fair baseline immediately before promotion, after fixing backtest data visibility and return math.

| Metric | Value |
|---|---:|
| Positions | 933 |
| Gross capital put in | 484.25 TAO |
| Total P&L | +191.61 TAO |
| Closed P&L | +177.67 TAO |
| P&L excluding top 1 trade | +152.79 TAO |
| ROI on gross | +39.57% |
| Strategy gates passing | 2 / 4 |

Strategy issues:

- A passed and stayed stable.
- C passed but was under-sized at 0.25 TAO.
- C1 made money but was too dependent on its biggest winner.
- N2 made money in total but had negative median return, meaning the average entry quality was too weak.

## Promoted Engine

Promoted generation rules:

- A: delayed confirmation, unchanged.
- N2/B: N2-v3. Requires score-slope improvement, parabolic score >= 55, flow score >= 60, 7d price move between +5% and +50%, and 30d price move <= +50%.
- C: same Sleeping Giant trigger, but size increased from 0.25 TAO to 0.5 TAO.
- C1: same floor-revival entry trigger, but the simulator takes 50% profit at +25x and trails the rest.

Promoted backtest after regenerating and repopulating `backtest_trades`:

| Metric | Value |
|---|---:|
| Positions | 722 |
| Gross capital put in | 414.00 TAO |
| Total P&L | +257.62 TAO |
| Closed P&L | +239.33 TAO |
| P&L excluding top 1 trade | +231.97 TAO |
| ROI on gross | +62.23% |
| Strategy gates passing | 4 / 4 |

Strategy metrics:

| Strategy | Trades | P&L | Median Return | Profit Factor | Top1 Share | Gate |
|---|---:|---:|---:|---:|---:|---|
| A | 106 | +35.41 | +0.6% | 5.07 | 12.7% | Pass |
| C | 123 | +34.22 | +6.6% | 5.81 | 18.1% | Pass |
| C1 | 306 | +154.51 | +2.4% | 13.24 | 16.6% | Pass |
| N2 | 187 | +33.48 | +1.7% | 5.94 | 15.9% | Pass |

## What Changed In Code

Backtest/reporting:

- `src/api/routers/backtest.py`
  Adds `/api/v1/backtest/portfolio` for portfolio P&L, strategy robustness, subnet summaries, and every position.

- `frontend/src/pages/BacktestPortfolio.tsx`
  Adds the `/backtest` page with tables for strategy, subnet, and position P&L.

- `src/backtest/robustness.py`
  Adds robustness metrics and gates.

- `src/backtest/scenarios.py`
  Defines scenario transforms and promoted/current sizing.

- `src/backtest/strategy_robustness_report.py`
  CLI report for scenario metrics.

- `src/backtest/promotion_guard.py`
  Pass/fail guard before promotion.

Strategy generation:

- `src/backtest/approved_strategy.py`
  Promotes N2-v3 entry generation.

- `src/backtest/approved_trade_simulator.py`
  Adds C1 50% take-profit at +25x and keeps trailing the remainder.

- `src/backtest/strategy_c_backtest.py`
  Promotes C sizing to 0.5 TAO.

- `src/backtest/populate_approved_trades.py`
  Loads Strategy C at promoted sizing and computes returns from P&L/size.

Live scanner parity:

- `src/trading_signals.py`
  Shared promoted scanner rules for API and position tracking.

- `src/api/routers/scanner_router.py`
  Uses shared promoted scanner rules and exposes `/api/v1/scanner/dry-run`.

- `src/pipeline/position_tracker.py`
  Uses shared promoted scanner rules for dry-run and guarded optional inserts.
  Pipeline/default mode only closes stops; new inserts require explicit operator approval.

Trading hardening:

- `src/db/migrate_trading_hardening.py`
  Adds C1 partial-take-profit state columns and the `trade_execution_ledger` audit table.

- `src/pipeline/position_tracker.py`
  Tracks C1 partial take-profit for open rows, applies capital/risk limits, and records approved tracked inserts in the ledger.

- `src/config.py`
  Makes risk limits environment-configurable: `TRADING_MAX_NEW_TAO`, `TRADING_MAX_TOTAL_OPEN_TAO`, and `TRADING_MAX_NEW_POSITIONS`.

- `src/api/routers/execution.py`, `frontend/src/pages/ExecutionLedger.tsx`
  Adds a read-only Execution page for ledger events and reconciliation status. It does not place orders.

- `src/pipeline/execution_reconciliation.py`
  Adds a read-only CLI report for ledger/fill reconciliation readiness.

- `tests/test_position_tracker.py`, `tests/test_scanner_backtest_parity.py`
  Cover partial take-profit math, operator approval, risk-limit blocking, and scanner/backtest trigger parity.

- `src/backtest/scanner_parity_report.py`
  Replays scanner rules over historical `backtest_trades.entry_date` dates and compares insertable scanner signals against promoted backtest entries.

Notes tab fix:

- `src/api/main.py`
  CORS now allows non-GET methods so subnet Notes can create, update, and delete notes from the browser.

Dry-run UI:

- `frontend/src/pages/Scanner.tsx`
  Shows the promoted insert dry-run plan above the live signal table.

- `frontend/src/api.ts`
  Adds typed `/scanner/dry-run` fetch support.

## Current Dry-Run State

As of the latest dry-run on 2026-04-30 after regenerating backtest rows from the same local DB used by the scanner:

| Metric | Value |
|---|---:|
| Total signal rows | 23 |
| Already open rows | 23 |
| Would insert rows | 0 |
| Risk-blocked rows | 0 |
| Required capital | 0.0 TAO |
| Open tracked capital | 77.0 TAO |

By strategy:

| Strategy | Signals | Already Open | Would Insert | Risk Blocked | Required TAO |
|---|---:|---:|---:|---:|---:|
| C | 10 | 10 | 0 | 0 | 0.0 |
| C1 | 13 | 13 | 0 | 0 | 0.0 |

There are no current would-insert rows because all current insertable signals already have open tracked positions.

## Historical Parity Status

Command:

```bash
DATABASE_URL='postgresql://tao:...@127.0.0.1:5432/tao_fund' python3 -m src.backtest.scanner_parity_report --limit 10 --chronological
```

Latest result:

| Metric | Value |
|---|---:|
| Days checked | 10 |
| Expected signals | 35 |
| Matched signals | 35 |
| Missing signals | 0 |
| Extra insertable signals | 0 |
| Failed days | 0 |

Interpretation: latest 10 historical entry dates pass chronological parity after aligning A/B weekly checkpoints, separating active signals from insertable signals, matching C/C1 observation lookbacks, seeding already-open positions at the start of the replay window, and regenerating `backtest_trades` from the same local DB used by the scanner.

## Safe Operating Commands

Dry-run API:

```bash
curl http://127.0.0.1:8000/api/v1/scanner/dry-run
```

Dry-run from Python:

```bash
DATABASE_URL='postgresql://tao:...@127.0.0.1:5432/tao_fund' python3 -m src.pipeline.position_tracker --dry-run
```

Apply open-signal inserts only when explicitly confirmed:

```bash
DATABASE_URL='postgresql://tao:...@127.0.0.1:5432/tao_fund' python3 -m src.pipeline.position_tracker --apply-open-signals --confirm-insert --operator YOUR_NAME
```

Close stopped tracked positions:

```bash
DATABASE_URL='postgresql://tao:...@127.0.0.1:5432/tao_fund' python3 -m src.pipeline.position_tracker --close-stops
```

Run full tracker, including closes and inserts, only when explicitly confirmed:

```bash
DATABASE_URL='postgresql://tao:...@127.0.0.1:5432/tao_fund' python3 -m src.pipeline.position_tracker --run-all --confirm-insert --operator YOUR_NAME
```

Execution ledger / reconciliation:

```bash
curl http://127.0.0.1:8000/api/v1/execution/ledger
curl http://127.0.0.1:8000/api/v1/execution/parity?limit=10
DATABASE_URL='postgresql://tao:...@127.0.0.1:5432/tao_fund' python3 -m src.pipeline.execution_reconciliation
```

Seed paper proposals from current dry-run:

```bash
curl -X POST http://127.0.0.1:8000/api/v1/execution/proposals \
  -H 'Content-Type: application/json' \
  -d '{"operator":"YOUR_NAME","note":"paper approval review"}'
```

Approve/reject is available from the `/execution` page. Approval inserts a tracked paper `backtest_trades` row only; wallet execution remains disabled.

## What Is Left

1. Add real wallet execution only behind the ledger.
   The ledger exists, but there is still no wallet transaction sender. That is intentional.

2. Add real fill reconciliation against chain/wallet state.
   The read-only reconciliation shell exists. Actual chain/wallet verification should be added only when real execution is introduced.

3. Keep expanding parity windows.
   Latest 10 historical dates pass chronological replay. Before real wallet execution, run broader windows and treat any mismatch as a blocker.

4. Decide production risk limits.
   Current defaults are max 2.0 new TAO per run, max 100.0 open tracked TAO, and max 4 new positions per run. They are configurable via environment variables and shown in scanner dry-run.
