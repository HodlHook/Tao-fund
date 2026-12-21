# TAO Fund Product, UX, and Strategy Upgrade Plan

## Summary
Build the app into a fund operating system, not a collection of research pages. The core workflow should answer five questions immediately: what do we own, what should we buy, what should we sell or trim, what staking/carry are we earning while holding, and how much risk/concentration do we have.

The main critique: current pages expose useful data, but they are too technical, fragmented, and strategy-code driven. A hedge-fund version needs a cockpit, signal queue, position/risk book, staking/carry layer, and research/promotion process that separates real alpha from lucky one-position dependence.

## Key Changes
1. Add a new default `Fund Cockpit` page.
   - Shows current capital deployed, open P&L, realized P&L, strategy attribution, top winning/losing positions, concentration, risk usage, and today's action queue.
   - Separates actions into `Buy Candidates`, `Hold/Add`, `Trim/Exit`, `Risk Blocked`, and `Needs Approval`.
   - Every signal must explain: thesis, trigger, invalidation, position size, expected risk, staking yield impact, and historical strategy quality.

2. Rework signal language from internal codes to fund-manager names.
   - Keep DB codes `A/B/C/C1/N2` internally.
   - Display names should be human: for example `Core Momentum`, `Liquidity Breakout`, `Floor Revival`, `Continuation Pullback`, `Approved N2`.
   - Every strategy gets a profile card: win rate, median return, average loss, max drawdown, top-winner dependence, typical holding time, and current regime fit.

3. Add a real position/risk book.
   - One page/table for every open subnet position: entry, size, current value, unrealized P&L, realized P&L, partial take-profit state, exit rule, stop/invalidation, staking status, yield earned, and next action.
   - Add portfolio-level risk metrics: gross exposure, available capital, max per-subnet exposure, max strategy exposure, largest winner dependence, largest loser, drawdown, and liquidity/slippage warning.
   - Make "would we be losing without one trade?" a first-class robustness metric.

4. Make staking/carry a first-class return engine.
   - Track whether alpha tokens are staked while position is open.
   - Attribute return into price P&L vs staking/carry P&L.
   - Add stake/unstake recommendation state only: `Stake`, `Keep Staked`, `Unstake Before Exit`, `Do Not Stake`.
   - Do not automate staking yet; first version is tracking and decision support.

5. Add TAO beta and futures overlay research.
   - Track whether strategy P&L is true subnet alpha or just TAO market beta.
   - Add TAO benchmark comparison to every backtest and live portfolio view.
   - Research a separate TAO overlay strategy: spot trend, futures hedge, or leverage only in backtest/paper mode.
   - No live futures execution in this phase.

6. Consolidate execution workflow.
   - Keep actual trading disabled.
   - Paper proposals remain the execution layer.
   - Execution page becomes an approval queue: proposed order, source signal, risk gate result, operator approval, paper execution result, and ledger event.
   - Scanner should feed this queue instead of feeling like a separate technical tool.

7. Reorganize navigation.
   - Primary pages: `Cockpit`, `Portfolio`, `Signals`, `Risk`, `Staking`, `Research`.
   - Move current `Backtest P&L`, `Scanner`, `Charts`, and `Execution Ledger` under advanced/research/operator sections.
   - Subnet detail pages should show current thesis, signal history, chart, notes, position state, staking state, and backtest history in one place.

## Interfaces
Add or aggregate these API surfaces:

- `GET /api/v1/fund/cockpit`: portfolio summary, P&L, risk, action queue, top attribution.
- `GET /api/v1/positions/current`: open positions with realized/unrealized/staking/exit state.
- `GET /api/v1/signals/queue`: normalized buy/hold/trim/exit candidates with explanations.
- `GET /api/v1/risk/summary`: exposure, limits, blocked signals, concentration, drawdown, liquidity warnings.
- `GET /api/v1/staking/carry`: staking status, estimated carry, realized carry, stake/unstake recommendations.
- `GET /api/v1/research/strategy-lab`: strategy scorecards, robustness, benchmark-vs-TAO, ex-top-winner results.
- `GET /api/v1/tao/overlay`: TAO benchmark and paper-only futures/hedge research metrics.

Existing strategy codes stay compatible. UI should translate them into readable strategy names and explanations.

## Test Plan
- Unit tests for return attribution: price P&L, realized P&L, partial TP P&L, staking/carry P&L, and total P&L.
- Unit tests for signal display mapping so `A/B/C/C1/N2` never appear unexplained in the main UX.
- API tests for cockpit aggregation, risk summary, positions, staking/carry, and signal queue.
- Backtest tests for robustness: current strategy, no-C1 scenario, core-only scenario, ex-top-winner scenario, and TAO benchmark comparison.
- Parity tests proving scanner/live signal queue still matches promoted backtest logic.
- E2E test for daily workflow: open cockpit, inspect a signal, inspect subnet detail, approve paper proposal, see position/ledger/risk update.
- UX acceptance test: a user can understand what to buy, what to sell, and why without knowing internal strategy code names.

## Assumptions
- Actual wallet trading and live futures execution remain out of scope.
- Staking is tracking/recommendation first, not automatic stake/unstake.
- TAO futures/leverage is research and paper simulation only until risk controls are proven.
- Existing conservative risk defaults remain until changed: small new trade size, capped total open exposure, capped new positions.
- The first implementation target is operator clarity and capital protection before adding more aggressive strategies.
