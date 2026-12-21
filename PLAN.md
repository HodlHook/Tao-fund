# TAO Fund — Master Plan

Last updated: 2026-04-20

---

## What This System Does

Institutional-grade Bittensor subnet intelligence platform. Two combined strategies:

1. **Parabolic prediction** — score subnets quantitatively to find which alpha tokens will go parabolic before they do
2. **Staking yield optimization** — once inside a subnet, maximize yield via validator selection and exit before the peak using flow-based leading indicators

Both strategies are crossbred: the scoring system tells you WHERE to stake, the staking framework tells you HOW to stake and WHEN to exit.

---

## Completed Work (as of 2026-04-08)

### Phase 1 — Data Pipeline ✅
- PostgreSQL 16 (Docker `tao_postgres`)
- Python pipeline (Docker `tao_pipeline`) polling every epoch (~72 min via APScheduler)
- TaoStats REST API client, rate-limited, paginated
- 415-day backfill complete (Feb 14 2025 → Apr 2026) for all 129 subnets
- Tables: `subnet_pool_snapshots`, `subnet_emission_snapshots`, `deregistration_snapshots`, `validators`, `validator_stake_snapshots`, `validator_weight_snapshots`, `validator_emission_snapshots`, `subnet_scores`, `validator_scores`, `consensus_signals`, `pipeline_runs`

### Phase 2 — Scoring Engine + Frontend ✅
- **Parabolic Score**: percentile-ranked composite, range typically 55–65 for top subnet
- **Weights**: Flow 15% / Liquidity 65% / Quality 20% (calibrated via grid search)
- **Validation (Oct 2025 → Jan 2026)**: Sharpe 7.27, mean 30d return +57.5%
- **Entry conditions**: score ≥55, flow ≥60, pool <50k TAO, 30d price flat/down
- **Exit**: Trail-25 (trailing stop 25% below peak) → +42.8% net P&L, 62% win rate, 105 trades
- React + Vite + Tailwind frontend with leaderboard, SubnetDetail, docs page

### Phase 3 — Validator Intelligence ✅
- `validator_ingest.py`: top 30 validators by alpha_rank → per-subnet stake positions each epoch
- `validator_scorer.py`: 200 validators scored (alpha_rank 40% / dominance 30% / active_subnets 20% / activity 10%)
- `consensus_detector.py`: ≥2 T1 validators staked = yellow signal, ≥3 = strong (purple)
- API endpoint: `GET /api/v1/subnets/{netuid}/consensus`
- Frontend: ConsensusBadge in leaderboard, purple consensus panel in SubnetDetail
- First run: 19 consensus signals; subnet 2 led (9 validators); strongest combined: subnet 7 (score 64 + 4 T1 validators)

---

## Staking Strategy Framework (designed 2026-04-08)

### Protocol Facts (verified)
- **Unstaking rate limit**: 1 per 360 blocks (~72 min). NOT days. The real exit constraint is AMM slippage on large positions.
- **Yield during exit**: Emissions accrue per-tempo on remaining stake. Stagger exit → still earning throughout.
- **Taoflow model (live since Nov 2025)**: Emissions = f(net TAO inflows), 30-day half-life EMA (~86.8 day effective window). No longer price-driven.
- **Structural edge**: Flow peak → emission peak ~30 days later → price peak. This lag is the exploitable window.
- **Test position**: Start with 1 TAO. Negligible slippage. Calibrate thresholds before scaling.

### 3-Layer Framework

**Layer 1 — Subnet Selection (weekly rebalance)**

Score each subnet:
| Metric | Weight |
|--------|--------|
| Net TAO inflow trend (7d + 30d) | 30% |
| Flow EMA slope | ~~20%~~ → **0%** (tested: hurts Sharpe at all configurations — lags the move) |
| Alpha price vs flow-implied value | 15% |
| AMM pool depth (TAO side) | 15% |
| Validator count + Nakamoto coefficient | 10% |
| Subnet age + emission consistency | 10% |

Hard disqualifiers: net outflows 2+ consecutive weeks / alpha >3x 90d MA / pool depth <10x position size / emissions declining YoY

Pre-filter: parabolic score ≥55 (from existing scoring engine)

**Layer 2 — Validator Optimization (~72 min cadence)**

Switch when: dividends below subnet median 2+ tempos / vtrust declining 3+ tempos / rank hits 0 / stake growing faster than emissions sustain

Do NOT switch to: >35% of subnet stake / <14 tempos old / rank=0 in last 30 tempos / validator you just left (5-tempo cooldown)

**Layer 3 — Exit Management (leading indicators only)**

Tier 1 signals (fire when 2+ active — start exit immediately):
- Net weekly inflows decelerating 2+ consecutive weeks
- Flow EMA slope turning negative
- Alpha price >2x flow-implied value
- T1 validators reducing own stake (on-chain)

Tier 2 signals (accelerate if already exiting):
- Root weight declining
- Emissions per tempo dropping
- AMM pool depth (TAO side) declining

Exit sizing:
- 2x Tier 1 → exit 25%
- 3x Tier 1 → exit 50% total
- +1 Tier 2 → exit 75% total
- +2 Tier 2 → full exit

Never exit >20% of position in single 360-block window (slippage control).

### Crossbreed Map

| Existing signal | Role in staking framework |
|-----------------|--------------------------|
| Parabolic score ≥55 | Layer 1 pre-filter for subnet entry |
| Flow component ≥60 | Confirms flow EMA is positive at entry |
| Consensus signal (T1 validators staked) | Confirms entry, size up |
| Phase 7 rotation (validators exiting) | Tier 1 exit trigger |
| Trail-25 | Price-side exit — whichever fires first wins |

---

## Planned Phases

### Phase 4 — Yield Intelligence + Staking Foundation ✅
**Completed: 2026-04-11**

1. **Flow EMA per subnet** ✅ — 30-day half-life EMA on tao_reserve daily deltas, slope stored in `subnet_scores` as `flow_ema_30d` + `flow_ema_slope`
2. **Subnet APY** ✅ — `(avg_emission_tao_per_day × 365 / tao_reserve) × 100`, stored as `emission_yield_7d` + `emission_yield_30d`
3. **Validator delegator APY** ✅ — `subnet_apy × (1 - take_rate)`, `/subnets/{netuid}/yield` endpoint + SubnetDetail validator selector panel
4. **Position sizing model** ✅ — shown in SubnetDetail: Normal = pool × 5%, Stressed = pool × 2%
5. **Frontend** ✅ — APY column in leaderboard, flow EMA slope arrows (↑↓→) next to flow score, position sizing + EMA context in SubnetDetail yield panel

### Phase 5 — Metagraph Intelligence ✅
**Completed: 2026-04-11**

- `metagraph_snapshots` table + vtrust columns on `subnet_scores` / `validator_scores`
- `TaoStatsClient.get_metagraph(netuid)` — `/api/metagraph/latest/v1`, top-40 subnets by score
- `metagraph_ingest.py` — per-subnet vtrust_avg, vtrust_median, validator/miner counts
- Scoring engine: vtrust replaces root_prop proxy in Quality score; ×0.5 penalty when vtrust < 0.3
- `/subnets/{netuid}/yield` returns `vtrust` + `vtrust_corrected_apy` per validator (sorted by risk-adj yield)
- Frontend: vtrust column in validator table (color-coded, ⚠ below 0.3), subnet vtrust card in yield panel, VtrustDot on leaderboard quality score
- **Pending data**: API key credits depleted; vtrust values populate automatically on next successful pipeline epoch

### Phase 6 — Validator Timing Intelligence (HIGH MOAT)
**Est: needs data until ~July 2026**

- Compute days-before-parabolic for each validator × subnet combination
- Validators who enter 7–30 days before price move = high timing score
- Conviction-weighted consensus: weight signal by timing score, not just count
- Early warning: T1 validator first stakes with no prior signal = pre-consensus alert

### Phase 7 — Cross-Subnet Rotation Tracker ✅
**Completed: 2026-04-11**

- `validator_rotation_signals` table — one row per (validator, netuid, epoch_block) event
- `subnet_scores.smart_money_exiting` — count of alpha_rank ≤ 30 validators reducing >20% in last 3 epochs
- `rotation_detector.py` — epoch-bucket stake deltas, classifies entering/exiting; uses latest data epoch not chain block
- Orchestrator: Phase 7 step after Phase 3C (consensus)
- API: `GET /subnets/{netuid}/rotations` — entering/exiting events + exit_signal flag; `sm_entering` + `sm_exiting` counts in leaderboard response
- Frontend: "Smart Money Flow" panel in SubnetDetail (⚠ EXIT SIGNAL banner when exit_signal=True); dedicated "Rotation" column in Leaderboard (▲N entering / ▼N ⚠ exiting)
- First run: 98 signals (78 entering, 20 exiting) — tao.bot (#1) entering netuid 34, Taostats (#2) + TAO.com (#3) entering netuid 50 (Synth)

---

## Validation Sprint — Results ✅
**Completed: 2026-04-16**

### Step 1 — VectorBT Backtesting Framework ✅
**`src/backtest/backtest_vbt.py`**

- Trail-25 path-dependent simulation working correctly across 415-day history
- Results: **111 trades, 58.6% win rate, +46.78 TAO P&L, Sharpe 2.884, Profit Factor 7.149, Max DD -6.19%**
- Walk-forward (4 rolling folds): avg Sharpe 3.42, +24.6% return, 64.3% win rate
- Entry conditions confirmed: parabolic_score ≥ 55, flow_score ≥ 60, pool < 50k TAO, 30d price change ≤ 5%

### Step 2 — Flow EMA Slope Signal Test ✅
**`src/backtest/ema_signal_test.py`** — 5-way VectorBT comparison

| Signal | Trades | Win Rate | P&L | Sharpe | Profit Factor |
|--------|--------|----------|-----|--------|---------------|
| Baseline (score≥55, flow≥60) | 111 | 58.6% | +46.78 | **2.884** | 7.149 |
| + slope > 0 (EMA gate) | 87 | 54.0% | +18.28 | 2.264 | 3.824 |
| + slope crossing 0→+ | 37 | 54.1% | +9.89 | 2.187 | 3.916 |
| No flow gate (flow=0%) | 362 | 54.7% | +1697 | 0.500 | 58.886 |
| No flow + crossing | 123 | 61.0% | +1344 | 0.688 | 153.670 |

**Key findings:**
- **EMA slope gate hurts in all forms** — slope turns positive too late; early move already priced in
- **Flow gate (≥60) is valuable** — removing it collapses Sharpe from 2.88 → 0.50
- **"No flow + crossing" +1344 TAO is a mirage** — 94.6% of P&L came from a single trade (subnet 96, held 5 months, +127,149%). Remove that one trade: -3 TAO. This is a lottery ticket, not a strategy.
- **Decision: EMA slope stays at 0% weight in scoring formula.** It's stored in `subnet_scores` for monitoring only. The flow gate (momentum/acceleration/sustainability) stays at 15%.

### Step 3 — Empirical Lag Test ✅
**`src/backtest/lag_analysis.py`** — charts in `data/charts/lag_analysis/`

- **30-day lag assumption is WRONG for 9/10 subnets**
- Flow → Reserve (emission proxy): median lag **2 days** (range 1–4d)
- Flow → Price: median lag **5 days** (range 0–34d)
- Note: `emission_tao_per_day` in DB was constant 20.0 (pipeline bug — fixed April 2026). Analysis used `tao_reserve` as emission proxy.

### Pipeline Bug Fixed ✅
`emission_tao_per_day` was stored as constant 20.0 (TaoStats API returns flat 1 TAO/epoch equal distribution, not dTAO pool-proportional). Fixed:
- `ingestion.py`: `ingest_subnet_emissions` now computes proportional share = `tao_reserve / sum_all_reserves`
- `orchestrator.py`: passes `pool_rows` to `ingest_subnet_emissions` so dTAO math is correct going forward
- Historical data still needs backfill rerun to correct old rows

---

## Backtest Results Library
**Last run: 2026-04-16 | 415-day history (Feb 2025 → Apr 2026) | Trail-25 exit | 1 TAO per trade**

All results from `src/backtest/setup_explorer.py`. Raw CSV at `data/backtest/setup_explorer_results.csv`.

### Signal Definitions Tested

| ID | Name | Entry Conditions | Pool | 30d Flat Gate |
|----|------|-----------------|------|---------------|
| A | Baseline (validated) | parabolic≥55, flow≥60 | <50k | ✅ |
| B | Yield carry | parabolic≥48, emission_yield_30d≥100% | <50k | ✅ |
| C | Smart money only | consensus validator_count≥2 | <100k | ✅ |
| D | Liquidity+quality, no flow | liquidity≥70, quality≥60 | <50k | ✅ |
| E | Momentum early | parabolic≥50, flow≥60 | <50k | ❌ (price can be rising) |
| F | Micro pool | parabolic≥45 | <10k | ✅ |
| G | vtrust quality | vtrust≥0.7, flow≥55 | <75k | ✅ |
| H | Relaxed A | parabolic≥50, flow≥55 | <75k | ✅ |
| I | SM rotation | sm_entering>0, parabolic≥45 | <100k | ✅ |
| J | Low threshold | parabolic≥45, flow≥50 | <50k | ✅ |
| K | Consensus + flow | consensus≥2, flow≥55 | <100k | ✅ |
| L | Micro pool + consensus | consensus≥2 | <10k | ✅ |
| M | Yield + consensus | emission_yield_30d≥50%, consensus≥2 | <100k | ❌ |
| N1 | Hybrid A∪E | A OR E conditions | <50k | mixed |
| N2 | E-only bucket | E conditions not passing A | <50k | ❌ |

### Full Results (sorted by Sharpe)

| Setup | Signals | Trades | Win% | P&L (TAO) | Sharpe | PF | Med Ret% | Top1% | +Months |
|-------|---------|--------|------|-----------|--------|----|----------|-------|---------|
| **A — Baseline** | 210 | 155 | 56.8 | +58 | **2.67** | 5.55 | +4.7 | 9.7% | 12/13 |
| E — Momentum early | 1060 | 465 | 44.9 | +141 | 1.63 | 3.72 | -4.9 | 16.0% | 12/14 |
| N1 — Hybrid A∪E | 1060 | 465 | 44.9 | +141 | 1.63 | 3.72 | -4.9 | 16.0% | 12/14 |
| G — vtrust ≥0.7 | 5 | 5 | 60.0 | +0.04 | 1.54 | 1.99 | +0.3 | 178% | 1/1 |
| **N2 — E-only bucket** | 850 | 395 | 43.0 | +104 | **1.40** | 3.28 | -7.9 | 21.7% | 11/14 |
| D — Liq+quality | 256 | 150 | 52.0 | +311 | 0.89 | 22.1 | +1.6 | 66.2% | 9/13 |
| K — Consensus+flow | 314 | 208 | 46.2 | +1162 | 0.52 | 56.4 | -2.1 | **95.7%** | 12/14 |
| H — Relaxed A | 355 | 246 | 50.0 | +1190 | 0.49 | 54.1 | 0.0 | **93.4%** | 12/14 |
| F — Micro pool | 2273 | 694 | 43.1 | +2529 | 0.47 | 30.8 | -5.4 | 44.0% | 12/14 |
| J — Low threshold | 663 | 410 | 45.9 | +1376 | 0.44 | 31.8 | -3.3 | 80.8% | 12/14 |
| L — Micro+consensus | 2803 | 727 | 38.8 | +1298 | 0.31 | 14.1 | -11.9 | 85.7% | 10/14 |
| C — Smart money | 2824 | 733 | 39.2 | +1298 | 0.31 | 14.1 | -10.8 | 85.6% | 10/14 |
| M — Yield+consensus | 122 | 92 | 28.3 | -1.62 | -0.93 | 0.64 | -1.8 | 0% | 0/1 |
| I — SM rotation | 90 | 84 | 31.0 | -1.68 | -1.25 | 0.62 | -2.2 | 0% | 0/1 |
| B — Yield carry | 56 | 44 | 18.2 | -1.58 | **-2.92** | 0.28 | -2.0 | 0% | 0/1 |

### Key Findings

**What works (Sharpe > 1.0):**
- **A (Baseline)** — best risk-adjusted. 57% win rate, median +4.7% per trade, 9.7% concentration. The control.
- **E (Momentum early)** — only setup with 3× more trades AND decent Sharpe (1.63). Drops the 30d flat gate, accepts price already turning up. Win rate falls to 45% but volume compensates.
- **N2 (E-only momentum bucket)** — E signals that don't pass A's strict criteria. Sharpe 1.40, 395 trades. Viable standalone, best used as a second allocation bucket at reduced size (0.5 TAO vs A's 1.0 TAO).

**The hybrid strategy:**
- Run A signals at **1.0 TAO** (high conviction, strict criteria)
- Run N2 signals at **0.5 TAO** (momentum plays, lower bar)
- N1 = A∪E at equal size = just E (because A⊂E). The value is in the *asymmetric sizing*, not the union.
- Expected: more total trades (~550), blended Sharpe ~1.8–2.0, better capital deployment

**Confirmed dead ends — do not revisit:**
- **B (Yield carry)** — Sharpe -2.92. High yield = high risk. These are tiny unstable pools that collapse.
- **I (SM rotation entering)** — Sharpe -1.25. Rotation data too sparse (182 rows total), 31% win rate.
- **M (Yield+consensus)** — Sharpe -0.93. Neither signal helps the other when combined this way.

**Lottery traps — look good on P&L, driven by one trade:**
- K, H, J, C, L: Top1% = 80–96% of all P&L. All are driven by subnet 96 (Nov 2025, +127k%). Remove that trade → all go negative. Do not use.
- F (Micro pool): Top1% = 44%, more diversified, but Sharpe 0.47 is still too low and median return -5.4% means most individual trades lose.

**Signals that don't work as standalone entry gates:**
- Smart money consensus (validator_count≥2): good for confirmation, terrible for entry timing
- SM rotation entering: not enough signal density to trade
- vtrust≥0.7: only 5 signals in 415 days — not actionable yet (more data needed)
- Emission yield: inverse relationship — high yield = pool is too small/risky

### Hybrid Backtest — `src/backtest/hybrid_backtest.py`
**Two buckets, asymmetric sizing. Full results in `data/backtest/hybrid_backtest_results.csv`.**

| Strategy | Trades | Win% | P&L | Sharpe | Med Ret | Top1% |
|----------|--------|------|-----|--------|---------|-------|
| A only (1.0 TAO) | 155 | 56.8 | +58 | 2.67 | +4.7% | 9.7% |
| N2 only (0.5 TAO) | 395 | 43.0 | +52 | 1.40 | -7.9% | 21.7% |
| **Hybrid (A=1.0, N2=0.5)** | **465** | **44.9** | **+95** | **1.63** | -4.9% | 11.9% |
| Hybrid equal size (both 1.0) | 465 | 44.9 | +141 | 1.63 | -4.9% | 16.0% |

Per-bucket inside hybrid: A → 123 trades, Sharpe 2.76, 57% WR. N2 → 342 trades, Sharpe 1.36, 41% WR.

Walk-forward (4 folds, 60-day test windows):

| Fold | Period | Trades | Sharpe | WR% | P&L |
|------|--------|--------|--------|-----|-----|
| 1 | Aug–Oct 2025 | 101 | 2.37 | 48.5 | +20 TAO |
| 2 | Oct–Dec 2025 | 96 | 2.65 | 59.4 | +14 TAO |
| 3 | Dec–Feb 2026 | 99 | 3.00 | 59.6 | +9 TAO |
| 4 | Feb–Apr 2026 | 103 | 1.05 | 43.7 | +3 TAO |
| **avg** | | **100/fold** | **2.27** | **52.8** | **+12 TAO** |

**Conclusion:** Hybrid is the recommended live strategy. 3× trade frequency vs A alone, walk-forward Sharpe 2.27, 11/14 positive months. Fold 4 Sharpe drop (1.05) reflects harder recent market conditions — monitor.

### Next Backtest Ideas
- Test consensus as a *size multiplier* on A (enter A signals with 2× size when consensus≥2)
- Test vtrust as a quality gate on E (E conditions + vtrust≥0.5) — needs more data accumulation
- Collect more vtrust and rotation data — both signals are data-limited, not logic-limited
- Re-run all setups in 6 months with expanded history to confirm walk-forward stability
- **[QUEUED]** Relative-strength entry filter — see Research Findings below

---

## Research Findings — Entry & Exit Optimization

*Added 2026-04-24. Scripts in `src/backtest/`. All use Trail-25 exit unless stated otherwise.*
*Purpose: record what we tried, what worked, and critically, what the data revealed that we didn't expect.*

---

### Finding 1 — ATH Entry Pattern (manual chart inspection, ~10% of trades)

**Observation:** Reviewing backtest charts across 13 subnets, almost every loss shared one signature: `entry_price ≈ local_ATH`. When the entry price equals or is within 5% of the recent peak, it almost always loses (−22% to −36%). When the entry price is <50% of the local ATH, the trade is almost always a large winner (+67% to +169%).

**Mechanism:** Strategy A and N2 signals fire during price rises (inflows change the score). Sometimes the price is already peaking when the signal fires — the strategy catches the top, not the recovery.

**What we tried:** ATH filter (skip if entry_price ≥ 95% of local ATH). **Verdict: too dumb** — at entry time you cannot know if the current price IS the top. You only know the ATH in retrospect.

---

### Finding 2 — Tight Initial Stop Experiment (`src/backtest/stop_comparison.py`)

**Hypothesis:** Instead of ATH filter, use a tight initial stop (−5% to −10%) that converts to Trail-25 once the trade is confirmed (price reaches +10%–+20%). Fakeouts drop immediately; real recoveries prove themselves first.

**Variants tested:** Tight-5%→+10%, Tight-7%→+12%, Tight-7%→+15%, Tight-10%→+15%, Tight-10%→+20%

**Result: All variants worse than baseline.**

| Variant | Total PnL | Win Rate | ΔPnL vs baseline |
|---|---|---|---|
| Baseline Trail-25 | +1,052,488% | 54.1% | — |
| Tight-10%→+15% (best) | +1,013,983% | 42.9% | −38,504% |

**Why it fails:** The biggest winners (netuid 90, +1,200%) dipped 10–16% below entry before exploding. A tight stop systematically kills multibaggers. The trades it "saves" (fakeouts that drop to −10%) are outnumbered in value by the winners it kills.

**Key insight from the "hurt" trades:** The 1,000%+ winning trades (C1 strategy, crashed giants) had volatile early price action near the floor — they naturally dip before running. Any fixed initial stop will cut these.

---

### Finding 3 — Reserve Growth Entry Filter (`src/backtest/reserve_filter_backtest.py`)

**Hypothesis:** Fakeout entries (price rises on no real inflow) can be filtered by requiring TAO reserve to be growing at entry. Genuine recoveries should have inflows; fakeouts are price-only moves.

**Variants tested:** 7d/14d/3d reserve change at thresholds 0%/3%/5%/8%/10%/15%; accelerating (7d > 14d).

**Result: All variants worse than baseline. The filter is inverted.**

Critical distribution finding:
```
Threshold    Winners    Losers
chg7 >=  8%   76.4%     82.3%   ← losers have MORE reserve growth
chg7 >= 10%   64.7%     73.8%   ← losers have MORE reserve growth
chg7 >= 15%   43.1%     60.1%   ← losers have MORE reserve growth
```

**Why it fails and what it reveals:** High reserve growth at entry means the price has already been moving strongly — you're buying something the market already knows about. The fakeout trades are actually the ones with the HIGHEST recent reserve growth. The real winners often have moderate, building inflows — not spikes.

**Additional finding:** C1 already passes every reserve filter ≤5% by design (rchg7 > 5% is built into its signal). C1 is immune to this problem because it requires inflows AND price near floor simultaneously — the combination catches genuine early recovery, not late-stage chasing.

---

### Finding 4 — Macro Ecosystem Filter (`src/backtest/macro_filter_backtest.py`)

**Hypothesis:** Individual subnet prices are correlated with the broader TAO ecosystem trend. If the ecosystem macro is bearish (all subnets falling), individual signals are likely noise. Gate entries on macro indicators.

**What we built:** Composite ecosystem index = median daily return across all 128 subnets (compounded). Applied 16 indicators as entry gates: SMA(7/14/30), EMA(14/21), RSI(14) at 40/50/60, MACD, Bollinger midline, Stochastic, Williams %R, ATR contraction, bullish/bearish divergence.

**Correlation test result:**
```
Median correlation (subnet vs index): 0.27
% with corr > 0.3:  41.4%
% with corr > 0.5:   0.0%
```
Correlations are too weak (0.27 median) to use the ecosystem index as a reliable proxy for individual subnet moves.

**Ecosystem index revealed a critical fact:** The average subnet lost **94% of its value in TAO terms** from Feb 2025 → Apr 2026 (index: 100 → 6). The ecosystem is in secular decline. This means every momentum indicator is almost always pointing "bearish" — only 50 of 212 Strategy A signals occurred when Price > SMA(7).

**Result: Every indicator gate loses total PnL. Best improvement in Sharpe is marginal (+0.107 for A with SMA7 but only 50 of 212 trades remain).**

**The inversion finding — most important result:**
Profitable trades happen DURING bearish macro, not bullish:
- Strategy A: bearish SMA7 trades = +7,443% PnL; bullish SMA7 trades = +947%
- Strategy N2: bearish = +13,491%; bullish = +512%
- Strategy C1: bearish = +774,559%; bullish = +255,534%

**Why:** Strategies A, N2, C1 are counter-cyclical by design. C1 explicitly buys crashed subnets (bad times). A buys flat/depressed subnets. These strategies profit by finding outliers during downtrends. A macro gate telling you "only buy during broad rallies" destroys them.

**One signal with partial value:** Bullish divergence on the ecosystem index (ecosystem price making lower lows but RSI not confirming → selling pressure weakening) shows consistently higher win rates across all strategies (+8–12pp win rate improvement). It doesn't improve total PnL because it filters out too many trades, but it identifies a regime where individual signals have better follow-through.

---

### Finding 5 — What Actually Differentiates Winners from Losers

After 3 failed filter experiments, the clearest picture:

1. **Winners are outliers fighting the macro trend** — they succeed because of subnet-specific fundamentals, not because the macro is supportive. Any macro gate removes them.

2. **Losers are subnets riding a temporary broad wave** — when many subnets rise together briefly, individual signals fire but the move is unsustained. These are "tide-lifting-all-boats" entries.

3. **The discriminating feature is RELATIVE PERFORMANCE** — does this specific subnet's price/reserve outperform the ecosystem at the time of entry? A subnet going up while everything else is flat/down is a genuine outlier. A subnet going up while everything else also goes up is riding the tide.

---

### Finding 6 — Relative Strength Filter (`src/backtest/relative_strength_backtest.py`)

**Hypothesis:** Subnets outperforming the ecosystem index at entry are genuine outliers fighting the macro trend — better entries. Subnets underperforming are just riding a broad wave.

**Filter:** `RS(Nd) = subnet_Nd_return − ecosystem_Nd_return`. Enter only when RS > threshold.
Variants: 3d/7d/14d windows × 0%/3%/5%/10%/15% thresholds.

**Results by strategy:**

| Strategy | Baseline Sharpe | Best RS filter | Filtered Sharpe | ΔSharpe | PnL kept |
|---|---|---|---|---|---|
| A | 0.364 | none (all hurt) | — | — | — |
| N2 | 0.192 | RS(7d) > 5% | 0.207 | +0.015 | 694/850 trades, −5% PnL |
| C1 | 0.064 | RS(7d) > 10% | 0.316 | +0.252 | 1460/2837 trades, **−93% PnL** |

**The distribution finding — same inversion as reserve and macro:**
```
RS(7d) >= 10%   Winners 51.3%   Losers 58.5%   Δ = −7.2pp  ← LOSERS more likely
RS(7d) >= 15%   Winners 23.6%   Losers 34.5%   Δ = −10.9pp ← LOSERS more likely
```
At high RS thresholds, losers are MORE likely to pass than winners. Exactly the same pattern as Finding 3 (reserve growth) and Finding 4 (macro indicators).

**Strategy A sweet spot:**
- A winners: median RS(7d) = **+5.0%** at entry
- A losers: median RS(7d) = **+10.9%** at entry

Winners entered when the subnet was slightly outperforming (+5%), losers entered when it was already strongly outperforming (+10.9%). The ideal is moderate relative strength, not maximum.

**C1 Sharpe improvement is misleading:** RS > 10% for C1 gives Sharpe 0.316 but cuts 93% of PnL. C1's baseline Sharpe is low (0.064) precisely because it has massive outlier trades (1000%+) that inflate variance. The RS filter removes those outliers and leaves only moderate-return trades — better Sharpe ratio, but those big trades ARE the purpose of C1.

**Consistent pattern across all four experiments (Findings 2–6):**
High momentum at entry (reserve spike, macro rally, strong relative strength) = buying something that already ran = more likely to lose. The best entries share: moderate signals, not peak signals. This is structurally why the strategies work — they look for subnets that haven't moved yet.

**Conclusion:** No filter tested so far improves Strategy A. N2 sees a marginal Sharpe gain from RS(7d) > 5% with minimal PnL sacrifice — worth adding as a soft gate. C1 is untouchable; any filter that removes its big outlier trades defeats the strategy's purpose.

**Dead ends (do not revisit without new insight):**
- Tight initial stop (Finding 2): kills multibaggers
- Reserve growth filter (Finding 3): inverted — high reserve growth = worse
- Macro ecosystem filter (Finding 4): ecosystem is in secular decline; strategies are counter-cyclical
- Relative strength > 10% (Finding 6): inverted above that threshold

**Still open:** Why do A signals fire with RS(7d) +10.9% at losing entries? Likely the June 2025 broad-market rally where 40+ subnets all had brief +15% spikes simultaneously — each subnet's individual spike looks specific but is actually market noise.

---

### Finding 7 — Confidence Sizing (`src/backtest/confidence_sizing_backtest.py`)

**Result: No sizing variant improves Sharpe, but the confidence score distribution reveals a genuine signal.**

Per-factor correlations (point-biserial, factor present vs absent vs PnL%):

| Factor | Strategy | Correlation | Signal? |
|---|---|---|---|
| Score ≥ 62 | A | +0.133 | ✅ yes |
| Score ≥ 62 | N2 | +0.113 | ✅ yes |
| Score ≥ 62 | C1 | −0.029 | ❌ inverted |
| Floor proximity ≤ 10% | C1 | +0.059 | ✅ yes (+1239% vs +233%) |
| RS(7d) sweet spot [0,8%) | C1 | +0.068 | ✅ yes (+950% vs +107%) |
| RS(7d) sweet spot | A/N2 | ≈ 0 | ❌ no signal |
| Consensus ≥ 2 validators | ALL | −0.007 | ❌ inverted — +1.5% vs +274% |
| Reserve build (14d>7d) | ALL | ≈ 0 | ❌ no signal |

**Confidence score distribution (0–5 scale) — most important result:**

| Score | n | Win Rate | Avg PnL% | Median PnL% |
|---|---|---|---|---|
| 0 | 850 | 47.8% | +27.2% | −2.1% |
| 1 | 1606 | 54.1% | +173.2% | +5.4% |
| 2 | 1197 | 55.4% | +512.5% | +6.8% |
| 3 | 232 | **68.5%** | +591.7% | **+18.8%** |
| 4 | 14 | **92.9%** | +28.3% | **+33.7%** |

Monotonic improvement in win rate and median return as confidence increases. Score 3 (68.5% WR, +18.8% median) is the most reliable regime. Score 4 only has 14 trades — too small to act on yet.

**Why sizing variants fail despite the signal:**
The composite sizing (e.g. 2-tier 0.5/1.5×) hurts because it sizes DOWN score-0 trades, but C1's massive 1000%+ outlier wins are concentrated in score-0 to score-2 (floor proximity and RS sweet spot rarely fire together on the same C1 trade). Sizing down score-0 removes these outliers. You can't capture C1's outlier returns and also apply a confidence-size penalty simultaneously.

**Consensus factor — fixed and re-run. Result: inverted.** After fixing the date window (checking 30-day lookback instead of exact date match), consensus matched 63 of 3899 trades. But mean PnL for those 63 trades is +1.5% vs +274.3% for no-consensus. Correlation −0.007. Reason: by the time a consensus signal exists AND an independent entry strategy also fires, the move is already in progress — the consensus validators staked earlier, and the entry is now at a later, less favourable price. Consensus is a lagging confirming indicator, not a leading one. **Dead end as an entry confidence factor.** Continue using it as a position-confirm UI signal, not as a size multiplier.

**Score 4 result:** With the consensus fix, score 4 has 20 trades (was 14 with buggy data). Win rate 60% — much lower than the buggy 92.9%. Score 3 remains meaningful: 247 trades, 67.6% WR, +17.5% median.

**What is actionable:**
- For Strategy A specifically: score ≥ 62 is a real positive predictor (+0.133 correlation). Consider `size = 1.5 TAO when score ≥ 62` as a standalone A-only multiplier.
- Floor proximity ≤ 10% for C1 is the strongest absolute effect: +1239% vs +233%. Consider separate position-size tier for C1 entries very close to floor once sample size grows.
- The 2-tier sizing (0.5/1.5×) is consistently the worst variant — never use it. It sizes down the majority of trades (score 0–2) which hold the most PnL.

---

### Finding 8 — Dynamic Exit Timing (`src/backtest/exit_timing_backtest.py`)

**Result: V4 (score-decay tighten) consistently wins. V1 (wider trail for proven winners) marginally helps C1.**

| Variant | A ΔSharpe | N2 ΔSharpe | A+N2 ΔSharpe | C1 ΔSharpe |
|---|---|---|---|---|
| V0 Trail-25 baseline | — | — | — | — |
| V1 Trail-35 when up >50% AND >30d held | −0.044 | −0.003 | −0.011 | **+0.001** |
| V2 Trail-25 + outflow early exit | −0.020 | −0.025 | −0.023 | −0.003 |
| V3 RS-conditional trail (30%/20%) | −0.066 | −0.012 | −0.024 | −0.001 |
| **V4 Score-decay tighten to 15%** | **+0.001** | **+0.025** | **+0.017** | **+0.000** |
| V5 V2+V3 combined | −0.062 | −0.033 | −0.040 | −0.003 |

**How V4 works:** When parabolic score drops below 45 at a weekly checkpoint during a trade, the trail tightens from 25% to 15%. This exits losing trades earlier:
- N2 losers avg hold: 25.5 days (V0) → 17.4 days (V4). Avg loss: −19.8% → −17.1% (saves 2.7pp per losing trade)
- A+N2 ΔSharpe +0.017 is meaningful given that most other optimisations we've tested have been negative

**Why V4 works and others don't:** Exiting when the underlying **fundamentals weaken** (score decay) is a forward-looking signal tied to actual subnet health. In contrast, RS-conditional and outflow exits are price/flow signals that react to what's already happened — they tighten the stop exactly when the price is moving, causing premature exits on volatile trades.

**V2 (outflow exit) on C1 — interesting exception:** Total PnL improves massively (+1,030,093% → +1,260,005%, +22%). But Sharpe drops slightly (0.064 → 0.061). The reason: V2 converts 1,202 TRAIL_STOP exits to earlier OUTFLOW_EXIT exits on C1. The trades that exit early on outflow tend to be medium-return winners (profitable but not 10×+). By exiting them earlier, the remaining TRAIL_STOP trades are more concentrated in the true multibaggers — avg win jumps from +633% to +787%. But the early outflow exits have higher variance in timing, which slightly inflates standard deviation. The +22% raw PnL gain may be worth the marginal Sharpe cost in practice.

**V1 (trail-35 for proven winners) on C1:** Small PnL improvement (+1,030,093% → +1,042,300%) with 238 more STILL_OPEN exits vs V0. C1's winners run long (avg 81.4 days) — giving them 10% more trail room aligns with their character. Sharpe difference is +0.001 (noise level), but directionally correct.

**Recommended implementation from H2:**
1. Apply V4 to all strategies: tighten trail to 15% when score drops below 45. Improvement is small but consistent and directionally right.
2. Optionally apply V1 to C1 only: widen to Trail-35 when up >50% AND held >30d. Does not hurt, marginally helps.
3. Do NOT apply V2, V3, or V5 — all hurt Sharpe despite sometimes improving raw PnL. This is likely the June 2025 and similar periods when everything temporarily rallied together (broad wave). A subnet that rises +15% while the ecosystem rises +5% (RS = +10%) sounds specific — but if 40 subnets each have their own brief +15% spike in the same month, those spikes are each independent noise, not genuine breakouts.

---

### Finding 9 — Isolated A-Only Sizing (`src/backtest/a_sizing_test.py`)

**Result: close H1 for now. A-only score-based upsizing increases raw TAO but still reduces Sharpe.**

This isolated test removed the earlier composite-score noise and tested only the one A-specific factor that actually had signal: `parabolic_score >= 62`.

**Score distribution for Strategy A:**

| Score range | n | Win Rate | Avg PnL% | Median PnL% |
|---|---|---|---|---|
| 55–58 | 31 | 38.7% | +32.1% | −3.5% |
| 58–60 | 26 | 42.3% | −6.1% | −4.4% |
| 60–62 | 26 | 65.4% | +36.6% | +19.6% |
| 62–65 | 30 | 43.3% | +26.9% | −1.0% |
| 65+ | 99 | **63.6%** | **+58.5%** | **+22.6%** |

High scores do contain more upside, but not in a smooth enough way to support leverage-like position sizing.

**Sizing results:**

| Variant | Total TAO | Sharpe | ΔSharpe vs flat |
|---|---|---|---|
| Flat 1.0 TAO | +83.908 | 0.364 | — |
| Score ≥ 62 → 1.5× | +116.914 | 0.361 | −0.002 |
| Score ≥ 62 → 2.0× | +149.918 | 0.356 | −0.007 |
| Score ≥ 62 → 1.5×, else 0.75× | +112.440 | 0.356 | −0.007 |
| Score ≥ 62 → 1.5×, else 0.5× | +107.965 | 0.348 | −0.016 |
| Score ≥ 65 → 2×, ≥62 → 1.5× | +145.887 | 0.357 | −0.007 |
| Flat + V4 exit | +74.475 | **0.364** | **+0.001** |

**Interpretation:** The score signal is real, but it is not strong enough to justify larger sizing. Upsizing high-score A trades raises raw TAO because it concentrates exposure in the good tail, but it also amplifies variance and slightly worsens Sharpe every time.

**Conclusion:** Keep flat sizing for A. The useful implementation from this branch is still **V4 exit only**, not position sizing.

---

### Finding 10 — Combined Stack Test (`src/backtest/combined_upgrade_backtest.py`)

**Question:** Do the isolated winners still help once combined into one actual stack?

**Portfolios tested:**
- Baseline stack = `A baseline + N2 baseline + C1 baseline`
- Candidate stack = `A-v2 delayed 3d + N2-v2 score-slope>0 with V4 + C1-core`
- Candidate + full C1 = same as candidate, but keep full C1 instead of replacing it with C1-core
- Candidate + C1-core V1 = same as candidate, but use V1 wide-winner exit on C1-core

**Results (TAO-based mixed-strategy comparison):**

| Portfolio | Trades | Total TAO | Sharpe | Verdict |
|---|---|---|---|---|
| Baseline stack | 3899 | +5304.39 | 0.056 | control |
| Candidate stack | 1105 | +2377.53 | **0.065** | best quality, but too much return cut |
| **Candidate + full C1** | 3577 | **+5265.85** | **0.058** | **best deployable upgrade** |
| Candidate + C1-core V1 | 1105 | +2405.48 | 0.065 | good quality, too selective |

**Interpretation:**
- Replacing full C1 with only C1-core improves quality too much at the cost of too much TAO returned.
- The best practical version is:
  - `A`: use delayed confirmation 3d
  - `N2`: use score-slope > 0 and V4 exit
  - `C1`: keep full baseline C1 unchanged
- This preserves almost all total TAO (`+5304.39 → +5265.85`, only −0.7%) while improving Sharpe (`0.056 → 0.058`) and improving average loss (`−0.093 → −0.085 TAO`).

**Approved next version:**
1. `A-v2 delayed confirm 3d`
2. `N2-v2 score-slope > 0`
3. `N2 exit = V4` (tighten trail to 15% when parabolic score drops below 45 at weekly checkpoint)
4. `C1 unchanged`

**What NOT to deploy from this branch:**
- Do not replace full C1 with C1-core only
- Do not apply V1 to C1 as default
- Do not apply V4 globally to A/C1 as a mandatory rule

---

## Open Hypotheses — Queued for Testing

*Each hypothesis has: what we think, why we think it, how to test it concretely, success criteria, and known pitfalls. Update this section when a test completes — mark verdict and link to the finding.*

---

### H1 — Position Sizing by Signal Confidence

**Status:** tested and closed out by Findings 7 and 9.
**Verdict:** do not implement sizing changes. Confidence factors are descriptive, not robust enough for capital allocation.

**Hypothesis:** Not all entry signals are equally valid. A signal where multiple independent factors align should get a larger position than a borderline signal. Sizing up on high-conviction entries and down on weak ones should improve Sharpe without sacrificing total PnL.

**Why we think this might work:**
- Findings 2–6 show that filters consistently fail when applied as binary gates (in/out) — they cut too many good trades. But the same data shows that the *magnitude* of certain factors at entry does correlate with outcome. Strategy A winners had median RS(7d) = +5%, losers had +10.9% — not a clean threshold but a real gradient.
- Consensus validators already staked = T1 smart money confirms entry. Intuition: size up when T1 validators are already in.
- C1 floor proximity: entering at 5% above EMA floor is a better signal than 28% above. C1 already caps at 30% but within that range, closer is probably better.

**Confidence factors to score (0–1 each, sum = confidence score 0–5):**

| Factor | Low (0 pts) | High (1 pt) | Available data |
|---|---|---|---|
| Parabolic score | 55–58 | ≥ 62 | `subnet_scores.parabolic_score` |
| Floor proximity (C1 only) | 20–30% above floor | 0–10% above floor | computed from EMA floor |
| RS(7d) sweet spot | < 0% or > 10% | 0–8% | computed |
| Consensus validators | 0 | ≥ 2 T1 validators | `consensus_signals` table |
| Reserve growth pattern | 7d spike, 14d flat | 14d growth > 7d growth (building) | `subnet_pool_snapshots` |

**Position size mapping:**

| Confidence score | Position size |
|---|---|
| 0–1 | 0.5 TAO (half size) |
| 2–3 | 1.0 TAO (standard) |
| 4–5 | 1.5 TAO (high conviction) |

**Test variants:**
- V0: Flat 1.0 TAO (current baseline)
- V1: 2-tier (score 0–2 = 0.5×, score 3–5 = 1.5×)
- V2: 3-tier as above
- V3: Continuous scaling — size = 0.5 + confidence_score × 0.2 TAO
- V4: Only the single highest-signal factor (consensus alone as size multiplier)

**Success criteria:** Sharpe improves > +0.1 AND total PnL is not worse than baseline × 0.9. Win rate should stay similar — we're not filtering entries, just sizing them.

**Script:** `src/backtest/confidence_sizing_backtest.py`

**Known pitfalls:**
- Consensus data is sparse (only available for ~40% of signals) — weighting it too heavily will shrink effective sample
- Score magnitude may be a lookahead proxy: high score when you actually entered is not the same as knowing beforehand the score would be 65 vs 55
- Position sizing and Sharpe have a mathematical relationship — bigger positions on winners trivially improves PnL but also inflates risk. Must normalise properly.
- First step before building the full script: compute correlation of each individual factor with trade outcome (win/loss, final return%). If none of the 5 factors individually predicts outcome, the composite won't either.

---

### H2 — Dynamic Exit Timing

**Status:** tested and resolved by Finding 8.
**Verdict:** implement V4 globally; optionally keep V1-for-C1 as a future branch if optimising for raw PnL instead of Sharpe.

**Hypothesis:** The static Trail-25 exit treats all trades identically. A trade that is still outperforming the ecosystem after 30 days is a genuine outlier — hold longer (wider trail). A trade where inflows have reversed or the subnet score is decaying is in trouble — exit sooner.

**Why we think this might work:**
- Finding 4 showed the ecosystem is in secular decline. Winners persist for months against this tide by subnet-specific strength. Trail-25 sometimes exits these prematurely when the broad market dips and pulls the subnet down temporarily.
- Manual chart review showed TrajectoryRL C1 (Jun 2025): "great entry, exit could have been better but hit -25% trailing stop — after that it went up." The stop fired on a temporary broad market pullback, not on subnet-specific weakness.
- Reserve outflow is a leading indicator of price decline (lag of ~5 days from Finding 3 of the Validation Sprint). Monitoring it during a trade should give earlier exits on genuine reversals.

**Variants to test (each modifies exit logic only, entries unchanged):**

| Variant | Rule | Rationale |
|---|---|---|
| V0 | Trail-25 from entry (baseline) | current system |
| V1 | Trail-25 → widen to Trail-35 when trade up > 50% AND held > 30d | proven winner — give more room |
| V2 | Trail-25, but tighten to Trail-15 when weekly reserve change < −5% for 2 consecutive weeks | inflows reversed → exit sooner |
| V3 | Trail-25 + RS-conditional: while subnet RS(7d) vs ecosystem > 0%, trail = 30%; when RS turns negative, trail = 20% | subnet losing relative strength = move ending |
| V4 | Trail-25 + score decay: if parabolic score drops back below 45 at a weekly checkpoint, tighten trail to 15% | fundamentals weakening |
| V5 | V2 + V3 combined | inflow reversal OR relative strength loss → tighten |

**Data needed per variant:**
- V1: trade entry date + daily prices (already have)
- V2: `subnet_pool_snapshots.tao_reserve` during trade (already have)
- V3: ecosystem index (computed), daily prices during trade (already have)
- V4: `subnet_scores.parabolic_score` during trade — need to join scores to active trades by date

**Success criteria:** Any variant that improves Sharpe > +0.05 AND does not reduce total PnL by more than 10% vs baseline. Pay special attention to median trade duration — V1 should increase it on winners, V2/V3 should decrease it on losers.

**Script:** `src/backtest/exit_timing_backtest.py`

**Known pitfalls:**
- V3 (RS-conditional trail) requires computing the ecosystem index daily DURING each trade — adds ~5 minutes of run time. Worth it.
- V4 (score decay) requires weekly score lookups aligned to trade dates. Scores are only available at weekly checkpoints, so between checkpoints the signal is stale.
- Risk of overfitting: 5 variants tested on the same dataset. If V5 is the "best", verify it also improves on the walk-forward windows from the Hybrid Backtest (Folds 1–4) not just full-period.
- The TrajectoryRL case from manual review (stop fired on macro dip, then price recovered) is exactly what V3 should fix. But also check: how often does "macro dip" cause Trail-25 to fire on genuine reversals vs recoveries? If most Trail-25 exits are real reversals, V3 will hurt by holding through them.

---

## Next Phases (priority order)

### Phase 8 — Registration Intelligence
**Est: 1 day | Priority: Medium**

Registration burn cost is rising demand for a subnet slot — a quality signal currently missing from scoring.

- Backfill `registration_cost_tao` into `deregistration_snapshots` (already partially stored from API)
- Add `reg_cost_trend` to Quality score component: rising cost = demand signal
- New subnet radar: low age + low cost + smart money early entry + vtrust rising = early opportunity flag
- Frontend: show reg cost trend in SubnetDetail meta section

### Phase 9 — GitHub / External Quality
**Est: 2–3 days | Priority: Medium**

Catches abandoned subnets before the on-chain signals do.

- GitHub API: commits/week, contributors, last push date per subnet repo (URLs already stored in `subnets.github_url`)
- Ghost flag: `last_push_days > 60` + vtrust declining = team abandoned → quality penalty
- Add `github_activity_score` to Quality component (small weight ~5%)
- Frontend: activity badge in SubnetDetail meta section

### Phase 6 — Validator Timing Intelligence
**Est: build now, meaningful data ~July 2026**

Highest moat signal — needs 3+ months of rotation history to compute reliably.

- For each validator × subnet: compute how many days before a parabolic price move they first entered
- Validators who consistently enter 7–30 days early = high timing score
- Upgrade consensus signal: weight by timing score, not just validator count
- Early warning: T1 validator with high timing score entering with no other signal = pre-consensus alert
- **Can start building the computation framework now; signals become meaningful as data accumulates**

### Phase 10 — Bittensor SDK Direct Integration
**Partially complete. Priority: Medium.**

#### Done ✅
- `src/api_clients/substrate_rpc.py` — SubstrateRPCClient: direct Finney WebSocket via substrate-interface, query_map batching all subnets in one RPC call per storage item, uses OnFinality archive node (free, full historical state)
- `src/pipeline/pool_backfill_rpc.py` — 415-day historical pool backfill via RPC (one snapshot/day, fully resumable, skips already-stored blocks). **This ran successfully — it is why Charts has full price history for all subnets.**
- `src/api_clients/subtensor.py` — bittensor SDK wrapper for metagraph queries (lazy-init, graceful fallback)

#### Still Missing ❌
- **Real-time live feed**: pipeline still runs on TaoStats 72-min cadence. Need to wire SubstrateRPCClient into the live orchestrator for 15-min pool snapshots without using API credits.
- **vtrust/weight vectors from chain**: metagraph_ingest.py still hits TaoStats. Direct computation from subtensor metagraph not wired into pipeline.
- **Emissions from chain**: emission data still TaoStats-only. On-chain emission computation not implemented.
- **TaoStats is still required** for: validators, emissions, metagraph, scoring. Phase 10 only eliminated TaoStats for historical pool backfill so far.

### Phase C — Charts Page ✅
**Completed: 2026-04-20**

- `backtest_trades` DB table created + populated: 111 A/N2 trades + 115 Strategy C trades
- `GET /api/v1/subnets/{netuid}/chart` — price series + trades + trail-25 stop series (server-side)
- `frontend/src/pages/Charts.tsx` — subnet dropdown, strategy toggle (All/A/B/C), summary stats (trades, win rate, P&L)
- `frontend/src/components/charts/PricePanel.tsx` — ComposedChart: price line + entry/exit ReferenceLine per trade + trail-25 dashed line per trade
- `frontend/src/components/charts/TradeList.tsx` — trade table with strategy badge, dates, prices, return, P&L
- Strategy colors: A=emerald, B(N2)=violet, C=orange

### Phase S — Spike Analysis + Strategy C ✅
**Completed: 2026-04-20**

- `src/analysis/spike_research.py` — reverse-engineers signals preceding 10x–100x moves; excludes April 5–8 crash window; max precision achievable ~13–21% (structural ceiling — actual spike trigger is off-chain)
- **Strategy C: "Sleeping Giant / Hockey Stick"** — pchg7 > 8% + rchg7 > 5% + range_30d < 40% + pool < 3,000 TAO. Size: 0.25 TAO/trade.
- Results: **115 trades, 53.9% win rate, +16.62 TAO, Sharpe 2.385, Sortino 15.56, Profit Factor 5.60**
- Best trade: netuid=90, +1238%, +3.10 TAO. 9/13 positive months.
- `src/backtest/strategy_c_backtest.py` — standalone VectorBT backtest
- 115 Strategy C trades populated into `backtest_trades` with strategy='C'

### Phase C2 — Charts Page Improvements + Strategy C1 + Scanner ✅
**Completed: 2026-04-20**

#### Step 1 — Quick UI Fixes ✅
- `"Both"` → `"All"` in strategy toggle (`Charts.tsx`)
- `"N2"` display label → `"B"` in Charts.tsx buttons, PricePanel legend, TradeList badge
  - Note: N2 = Strategy B (E-only momentum bucket). DB/API keep "N2" internally; only display changes.

#### Step 2 — Log / Linear Toggle ✅
- Add `logScale: boolean` state to `Charts.tsx`
- `Log | Lin` toggle button in controls bar (right side)
- Pass `logScale` prop to `PricePanel`
- `YAxis` gets `scale={logScale ? "log" : "linear"}` + `domain={["auto","auto"]}` + `allowDataOverflow`
- Default: linear. Log scale essential for subnets that launched at 2–10 TAO and dropped to 0.001 TAO.

#### Step 3 — Chart Range Selector ✅
- Buttons: `1M | 3M | 6M | 1Y | ALL` in controls bar
- `chartRange` state: `"1M" | "3M" | "6M" | "1Y" | "ALL"`
- Frontend-only: slices the already-fetched 415-day price_series to the selected window
- Trades outside the window are hidden (entry/exit markers not rendered)
- Fixes readability for subnets 83–128 that launched at multi-TAO prices and dropped 95%+
- No API change needed — already fetching 415 days (full dTAO history from Feb 2025)

#### Step 4 — Strategy C1: "Crashed Giant Revival" ✅
Revised concept: **relative floor, not absolute price.**
The floor is wherever the market stops selling — not a fixed number.
Subnets 83–128 launched at 2–10 TAO, crashed 95%+, and are structurally at floor — same pattern as a new subnet at 0.002 TAO.

**Signal criteria:**
- `price < 20% of its 90-day rolling ATH` (down ≥80% from recent peak = at floor)
- `pchg7 > 5%` (price starting to revive)
- `rchg7 > 5%` (pool confirming the move)
- `range30 < 50%` (stabilised/compressed before this week's move — slightly more lenient than C's 40%)
- Pool cap: `50,000 TAO` (covers larger established subnets, unlike C's 3,000 TAO cap)
- Size: `0.5 TAO/trade` (more confidence than C since subnet is established)

**Results: 40 trades, 52.5% win rate, +7.54 TAO, Sharpe 3.089, Sortino 29.28, PF 5.42. 35 subnets captured.**
Best trade: netuid=95, +325%, +1.63 TAO. 6/12 positive months.
Note: only 1 subnet currently has price < 0.003 (netuid 82, ~0.00247 TAO). C1 relative-floor logic opens up 35 subnets historically.

**Files:**
- `src/backtest/strategy_c1_backtest.py` — VectorBT backtest with rolling ATH filter
- `src/backtest/populate_c1_trades.py` — inserts C1 trades into `backtest_trades`
- 40 C1 trades in DB with strategy='C1'
- UI: toggle order `All | A | B | C | C1`, C1 color yellow `#eab308`

#### Step 5 — Live Setup Scanner ✅
New page `/scanner` in nav (between Charts and Documentation):

**Backend:** `GET /api/v1/subnets/scanner`
- Reads last 40 days price + reserve data for all subnets from DB
- Computes live metrics: pchg7, rchg7, range30, pool size, price, rolling ATH
- Strategy A/B check: uses existing `subnet_scores` (parabolic_score, flow_score, pool, price_change_30d) — already scored by pipeline
- Strategy C check: pchg7>8%, rchg7>5%, range30<40%, pool<3000
- Strategy C1 check: price < 20% of 90d ATH, pchg7>5%, rchg7>5%, range30<50%, pool<50k
- Returns: `[{netuid, name, price, pool_tao, pchg7, rchg7, range30, signals: ["C","C1"]}]`

**Frontend:** `src/pages/Scanner.tsx`
- Table: Subnet | Price | Pool (TAO) | 7d price% | 7d pool% | 30d range | Active signals
- Signal badges colored A/B/C/C1
- Click row → navigate to `/charts?subnet={netuid}` (Charts page pre-loaded)
- Add `<Route path="/scanner">` + nav link "Scanner"

---

## Infrastructure: Data Persistence

**Current status (as of 2026-04-20):**
- DB only contains April 5–13, 2026 (9 days). The 415-day backfill that existed previously was lost — likely a `docker compose down -v` cleared the Postgres volume.
- Backtest CSV files in `data/backtest/` survived (not in Docker volume) — these are the only remaining record of historical trade signals.
- Pipeline has 139 failed runs since April 3: 68× rate-limit on pool endpoint (API credits depleted), 43× network unreachable (Docker DNS intermittent), rest are transient errors.

**Immediate actions needed (in order):**
1. Register 2–3 additional free TaoStats API keys — give live pipeline, metagraph, and backfill each a separate budget
2. Fix pipeline network drops — add restart policy + DNS fix to docker-compose.yml
3. Re-run 415-day backfill using `emission_pool_backfill.py` — ~4–5 hours in tmux on ThinkPad
4. After backfill: immediately `pg_dump` to a file outside Docker volumes — never lose this data again

**Permanent data protection strategy:**
- Nightly `pg_dump` cron job → compressed file on host filesystem (outside Docker)
- Keep last 7 daily dumps + 1 monthly
- Once Phase 10 (SDK) is live, historical data can be re-fetched from archive node if needed — but this takes hours and costs credits, so DB backups remain essential

---

## API Key Status
- Main key (`tao-24fa5685`) — credits depleted 2026-04-11, swapped to backfill role
- Backfill key (`tao-b83290db`) — currently the live pipeline key
- **Immediate action**: register 3 additional free keys — one for live pipeline, one for metagraph ingest, one for backfill
- **Long-term**: Phase 10 (SDK) eliminates TaoStats dependency for live data entirely; archive node needed for historical-only queries

---

## Exit Strategy Target State

**Current**: Trail-25 (price-only, trailing stop 25% below peak)

**Target**: Contextual Trail
- Widen stop (hold longer) when daily yield >0.1% (carry paying, let it run)
- Tighten stop when smart money exiting or vtrust decaying
- Override to immediate exit when vtrust <0.3
- Trail range: 10–35% dynamic
- Flow-based exit fires first when flow EMA slope turns negative (empirical median lag flow→price: ~5 days, not 30)

---

## Architecture Constraints (known issues)

| Constraint | Impact | Decision |
|------------|--------|----------|
| `pool/history/v1` date filter broken — always returns current state | Historical flow data only from pipeline start | Accepted — 415d of live data sufficient |
| `stake_balance/latest/v1` returns delegator rows; top validators (40k+ delegators) capped at 800 rows (max_pages=4) | Top validators only show root positions within cap | Show active_subnets via TaoStats field; track separately in UI |
| `stake_balance/history/v1` requires coldkey + hotkey + netuid | Can't bulk-fetch historical stake positions | Live-only; Phase 6 timing uses accumulated snapshots going forward |
| TaoStats free tier: 5 req/min, 10k req/month | Phase 3 validator ingest ~15 min per epoch | Two keys (live + backfill); API calls complete before any DB session opens |
| Never hold DB session open during API rate-limit sleep | Causes 10-min lock storms | Close session before any sleep; reopen after |
| Bittensor SDK adds Docker infrastructure complexity | Second service required alongside pipeline | Deferred to Phase 10 after metagraph value confirmed |

---

## Key Numbers

| Metric | Value |
|--------|-------|
| Subnets tracked | 129 |
| Backfill depth | 415 days |
| Scoring Sharpe (validation) | 7.27 |
| Mean 30d return (validation) | +57.5% |
| VectorBT trades (Trail-25) | 111 |
| VectorBT P&L (Trail-25) | +46.78 TAO |
| VectorBT Sharpe | 2.884 |
| Win rate | 58.6% |
| Walk-forward avg Sharpe | 3.42 (4 folds) |
| Empirical flow→price lag | 5 days median (not 30) |
| Top validators tracked | 30 (per epoch) |
| Validator scores | 200 |
| Consensus signals (latest) | 19 subnets |

---

## Stack

| Layer | Tech |
|-------|------|
| DB | PostgreSQL 16 (Docker `tao_postgres`) |
| Pipeline | Python 3.11, SQLAlchemy 2.0, APScheduler (Docker `tao_pipeline`) |
| API | FastAPI (Docker `tao_api`) |
| Frontend | React + Vite + Tailwind + recharts |
| Data source | TaoStats REST API (`api.taostats.io`) |
| Auth | `TAOSTATS_API_KEY` + `TAOSTATS_API_KEY_BACKFILL` in `.env` |
