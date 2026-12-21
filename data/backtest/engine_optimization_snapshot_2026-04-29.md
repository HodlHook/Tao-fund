# Trading Engine Optimization Snapshot

Date: 2026-04-29
Scope: Backtest engine before live scanner/execution changes.

## Why This Snapshot Exists

Before changing live trading, we need a fixed reference point. The key question is not only
"did total P&L go up", but also "is the engine less dependent on one lucky position".

There are two useful baselines:

1. Original tracked CSV baseline.
   This showed very high raw P&L because one C1 position was still marked open with about
   +601 TAO. It is useful to understand the earlier confusion, but it is not a robust
   quality baseline.

2. Corrected pre-promotion DB baseline.
   This is the fair comparison point immediately before promoting the new rules. It included
   restored Strategy C and corrected return math, and the dominant C1 position was no longer
   treated as the huge open winner.

## Corrected Pre-Promotion Baseline

Source: previous `backtest_trades` report before promotion.

| Metric | Old Current |
|---|---:|
| Positions | 933 |
| Gross capital put in | 484.25 TAO |
| Total P&L | +191.61 TAO |
| Closed P&L | +177.67 TAO |
| Open P&L | +13.94 TAO |
| P&L excluding top 1 trade | +152.79 TAO |
| P&L excluding top 5 trades | +131.83 TAO |
| ROI on gross | +39.57% |

| Strategy | Trades | Gross | P&L | Closed P&L | Median Return | Profit Factor | Top1 Share | Gate |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| A | 97 | 97.00 | +34.83 | +30.84 | +1.1% | 5.07 | 12.9% | Pass |
| C | 123 | 30.75 | +17.11 | +15.68 | +6.6% | 5.81 | 18.1% | Pass |
| C1 | 298 | 149.00 | +95.95 | +88.36 | +0.0% | 8.41 | 40.5% | Fail: top1 concentration |
| N2 | 415 | 207.50 | +43.72 | +42.78 | -5.4% | 3.17 | 12.2% | Fail: negative median |

Main problems:

- C1 was profitable, but still too dependent on its largest winner.
- N2 made money in total, but its median trade was negative, meaning most entries were not good enough.
- C was valid but under-sized at 0.25 TAO.
- Raw P&L was not enough to trust the engine because strategy quality was uneven.

## Promoted Engine Snapshot

Source: current populated `backtest_trades` after regeneration and promotion.

Promoted rules:

- A: delayed confirmation, unchanged.
- N2: promoted N2-v3, requiring score-slope improvement, parabolic score >= 55, 7d price move between +5% and +50%, and 30d price move <= +50%.
- C: same Sleeping Giant trigger, size increased from 0.25 TAO to 0.5 TAO.
- C1: same entry trigger, but simulator takes 50% profit at +25x and trails the rest.

| Metric | Promoted Current |
|---|---:|
| Positions | 722 |
| Gross capital put in | 414.00 TAO |
| Total P&L | +257.62 TAO |
| Closed P&L | +239.33 TAO |
| Open P&L | +18.29 TAO |
| P&L excluding top 1 trade | +231.97 TAO |
| P&L excluding top 5 trades | +199.05 TAO |
| ROI on gross | +62.23% |

| Strategy | Trades | Gross | P&L | Closed P&L | Median Return | Profit Factor | Top1 Share | Gate |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| A | 106 | 106.00 | +35.41 | +30.84 | +0.6% | 5.07 | 12.7% | Pass |
| C | 123 | 61.50 | +34.22 | +31.36 | +6.6% | 5.81 | 18.1% | Pass |
| C1 | 306 | 153.00 | +154.51 | +144.96 | +2.4% | 13.24 | 16.6% | Pass |
| N2 | 187 | 93.50 | +33.48 | +32.16 | +1.7% | 5.94 | 15.9% | Pass |

## Delta Versus Corrected Pre-Promotion Baseline

| Metric | Old | Promoted | Change |
|---|---:|---:|---:|
| Positions | 933 | 722 | -211 |
| Gross capital put in | 484.25 | 414.00 | -70.25 TAO |
| Total P&L | +191.61 | +257.62 | +66.01 TAO |
| Closed P&L | +177.67 | +239.33 | +61.66 TAO |
| P&L excluding top 1 trade | +152.79 | +231.97 | +79.18 TAO |
| ROI on gross | +39.57% | +62.23% | +22.66 percentage points |
| Strategy gates passing | 2 / 4 | 4 / 4 | Better |

Strategy-level interpretation:

- A stayed stable. It was already a core sleeve.
- C doubled P&L because the same valid trigger is now sized at 0.5 TAO.
- C1 became much more robust. P&L increased and top1 share fell from about 40.5% to 16.6%.
- N2 sacrificed some total P&L but improved quality: trades fell from 415 to 187, median return moved from -5.4% to +1.7%, and the strategy now passes the gate.

## Original Tracked CSV Note

The original tracked CSV had:

| Strategy | Trades | P&L | Issue |
|---|---:|---:|---|
| A | 97 | +35.17 | Fine |
| C1 | 294 | +659.49 | Dominated by one stale open winner; top1 share about 91.2% |
| N2 | 393 | +44.20 | Median return about -7.0% |

That explains the earlier question: "did one position create almost all profit?" Yes, in that stale snapshot the answer was effectively yes. Without that one C1 position, the matrix looked completely different. That is why we added concentration gates and stopped judging by raw P&L alone.

## Work Completed So Far

1. Added a backtest portfolio API and `/backtest` page.
   The page now shows gross capital by subnet, total profit, strategy robustness, and every individual A/B/C/C1 position.

2. Fixed missing backtest portfolio data.
   The backend now serves populated `backtest_trades` through `/api/v1/backtest/portfolio`.

3. Restored Strategy C.
   Strategy C is now generated from the Sleeping Giant trigger and merged into approved trades.

4. Fixed return math.
   Loader now treats `pnl / size_tao` as the source of truth, avoiding mixed percent/decimal return errors.

5. Added robustness gates.
   A strategy must have enough trades, positive closed P&L, positive ex-top P&L, profit factor >= 1.5, acceptable top-trade concentration, and non-negative median return.

6. Built research labs.
   `strategy_filter_lab.py` tests N2 entry filters.
   `c1_derisk_lab.py` tests C1 caps and partial take-profit rules.

7. Built scenario and promotion tooling.
   `strategy_robustness_report.py` compares scenarios.
   `promotion_guard.py` gives a pass/fail report before promoting a candidate.

8. Promoted robust generation rules.
   N2-v3 now generates N2 trades directly, C is sized at 0.5 TAO, and C1 partial take-profit is simulated in the approved trade generator.

9. Repopulated the backtest table.
   The current `/backtest` page now reflects the promoted engine.

## Current Conclusion

The promoted engine is better than the corrected pre-promotion baseline in the backtest:

- Higher total P&L.
- Higher closed P&L.
- Fewer trades.
- Less capital deployed.
- Higher ROI.
- Better P&L after removing the top winner.
- All four strategy sleeves pass robustness gates.

This is still a backtest. The next validation step before live scanner changes is to make sure the live scanner can reproduce these same entry rules exactly and then run it in dry-run mode.
