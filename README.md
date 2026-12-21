# TAO Fund — Subnet Parabolic Prediction System

Identifies Bittensor subnet tokens before they go parabolic by tracking **net TAO flows** (leading indicator) instead of price (lagging indicator). Combines parabolic prediction with staking yield optimization — the scoring system tells you WHERE to stake, the staking framework tells you HOW to stake and WHEN to exit.

**Academic basis:** SMB factor earns 1.01% daily (Sharpe 3.84). Small subnets with positive net TAO inflows outperform by 250%+ annually (arXiv, March 2026, 128 subnets, 406 days).

---

## Current Status

| Phase | Description | Status |
|-------|-------------|--------|
| Phase 1 | Data pipeline (PostgreSQL + TaoStats, 415-day backfill) | ✅ Complete |
| Phase 2 | Scoring engine + React dashboard | ✅ Complete |
| Phase 3 | Validator intelligence + consensus signals | ✅ Complete |
| Phase 4 | Yield intelligence + Flow EMA | ✅ Complete |
| Phase 5 | Metagraph intelligence (vtrust) | ✅ Complete |
| Phase 7 | Cross-subnet rotation tracker | ✅ Complete |
| Validation | VectorBT backtesting, walk-forward, hybrid strategy | ✅ Complete |
| Phase 6 | Validator timing intelligence | ⏳ Data accumulating (~July 2026) |
| Phase 8 | Registration intelligence | 🔜 Next |
| Phase 9 | GitHub / external quality signals | 🔜 Planned |
| Phase 10 | Bittensor SDK direct integration | 🔜 Planned |

**Key metrics (live):**
- 129 subnets tracked | 415-day backfill
- Scoring validation: Sharpe 7.27, mean 30d return +57.5% (Oct 2025 → Jan 2026)
- VectorBT backtest: 111 trades, 58.6% win rate, +46.78 TAO P&L, Sharpe 2.884
- Hybrid strategy (A + N2): 465 trades, walk-forward Sharpe 2.27, 11/14 positive months

**Trading engine optimization snapshot (2026-04-30):**
- Promoted generated backtest: 722 positions, +257.62 TAO P&L, +62.23% ROI on gross capital.
- All four strategy sleeves pass robustness gates: A, N2/B, C, C1.
- Live scanner now uses shared promoted dry-run rules, weekly score checkpoints, risk gates, operator approval, C1 partial take-profit tracking, and a read-only execution ledger. Latest 10-date scanner/backtest parity passes. Real wallet execution is not enabled.
- Full notes: [docs/trading_engine_optimization.md](docs/trading_engine_optimization.md)

---

## How It Works

### The Core Idea: Flow Precedes Price

Every Bittensor subnet has a dTAO AMM pool. When TAO flows into a small pool, the alpha token price moves sharply — the smaller the pool, the bigger the price impact of each new TAO.

The exploitable edge: **net TAO inflow is a leading indicator of price**. Price doesn't move until capital arrives. Capital accumulates over days or weeks before price reacts.

The Taoflow model (live since Nov 2025) formalised this: emissions are a function of net TAO inflows with a 30-day half-life EMA. This means:

- Flow increases → emissions increase (~30 days later)
- Emissions increase → alpha price increases
- Flow peak → emission peak → price peak (structural ~30-day lag)

The **structural edge:** the ~30-day lag between flow peak and price peak is the exploitable window. This system detects the flow inflection *before* the price reaction, not after it.

**Why most people miss this:**
- They track price (lagging indicator). We track net TAO flows (leading indicator).
- They watch after the pump. We identify 30–60 days before the pump.

**The AMM signal chain:**
```
Real TAO inflows into subnet's AMM pool
    ↓ (Net staking > unstaking, measured by 30-day EMA)
Higher TAO reserve in pool
    ↓
Emissions allocation increases (Taoflow model)
    ↓
More capital attracted to subnet
    ↓
Lower liquidity relative to trading volume
    ↓
Price impact amplifies (1% buy = 5% price move)
    ↓
Token goes parabolic (5x–100x)
```

---

### The Scoring Model

The Parabolic Score is a weighted average of three tier scores, each percentile-ranked 0–100 across all active subnets. Percentile ranking means scores are always relative — the best subnet typically scores 55–65, not 100, and shifts as the ecosystem changes.

#### ↑ Flow Score — 15%

- **Momentum (40%):** Net TAO in/out over 30 days. Positive = capital accumulating.
- **Acceleration (35%):** Is the weekly flow rate speeding up vs the monthly rate? Acceleration predicts a near-term price move.
- **Sustainability (25%):** Do all three windows (24h, 7d, 30d) agree on direction? Coherent inflows are stickier than spikes.

> Flow was the dominant signal in early dTAO (spring 2025) when the ecosystem was chaotic. As dTAO matured, pool structure became more predictive. The optimizer reduced Flow from 40% → 15%.

#### ⬡ Liquidity Score — 65%

- **Size Premium (50%):** Smaller pools score higher. A 10k TAO pool moves 5× more per new TAO than a 50k pool. This is the primary edge.
- **Trend (30%):** Is the pool growing vs its 30-day average? Expanding pools signal sustained inflow, not a one-day spike.
- **Slippage (20%):** How much does a 1k TAO swap move the price? High slippage = thin liquidity = bigger price impact potential.

> The dominant signal after calibration. Validated Sharpe 7.27 vs 5.19 for the old 40/35/25 weights. Pool structure determines how much the next dollar of inflow matters.

#### ✦ Quality Score — 20%

- **vtrust (40%):** Average consensus trust score across validators. Low vtrust = validators disagree on weights — a sign of instability or manipulation. ×0.5 penalty if vtrust < 0.3.
- **Alpha Participation (35%):** High alpha reserve = more stakers earning yield inside the subnet. Proxy for community engagement.
- **Deregistration Safety (25%):** Distance from the deregistration queue. Subnets near the bottom are at risk of shutdown.

> A filter, not a driver. vtrust replaced the root_prop proxy in Phase 5 for a direct measure of validator consensus health.

#### How the Weights Were Calibrated

The weights (15 / 65 / 20) were produced by a grid search across ~120 combinations against the full dTAO price history (Feb 2025 → Apr 2026):

| Weights (Flow / Liq / Quality) | Sharpe 30d | Mean 30d return |
|-------------------------------|-----------|-----------------|
| 15 / 65 / 20 ← current        | 7.27      | +57.5%          |
| 40 / 35 / 25 ← previous       | 5.19      | +35.3%          |

Validation set: Oct 2025 → Jan 2026 (14 weekly checkpoints, held out during optimization).

---

### Entry Conditions

An entry requires all three gates simultaneously:

**Gate 1 — Liquidity Gate: Pool < 50k TAO AND Liquidity Score ≥ 65**
The primary edge. Small pool actively growing relative to its 30-day average. A big pool with great flow is not a setup — the capital inflow is diluted.

**Gate 2 — Flow Gate: Flow Score ≥ 60**
Capital needs to be actively arriving. Above 60 means top 40% for net inflows across all three windows.

**Gate 3 — Price Gate: 30d change flat or negative (≤ +5%)**
The move hasn't happened yet. If 30d price is already +40%, you are chasing. You want flow present but price not yet reacted.

> **Composite signal:** Parabolic Score ≥ 55 + all three gates + strong consensus (◈ purple badge) = highest-conviction setup the system can produce. Two independent sources — quantitative pool mechanics and smart-money positioning — catching the same subnet simultaneously.

---

### Flow EMA: The Leading Indicator

Each subnet's TAO reserve changes every epoch. The Flow EMA is a 30-day half-life exponential moving average applied to daily deltas — giving recent inflows ~4× more weight than inflows from a month ago.

- **flow_ema_30d:** Positive = net inflows dominant. Negative = outflows dominant.
- **flow_ema_slope:** Rate of change of the EMA. Positive = accelerating. Negative = flow has peaked.
- **Slope arrow in leaderboard:** ↑ = accelerating, → = flat/stable, ↓ = decelerating.

> When the Flow EMA slope turns negative, the emission peak is approximately 5 days away (empirical median — not the theoretical 30-day lag). This fires before any price-based indicator.

---

### Yield Intelligence: APY & Position Sizing

- **Subnet APY:** `(avg_emission_tao_per_day × 365 / tao_reserve) × 100`
- **Delegator APY:** `subnet_apy × (1 − take_rate)`
- **vtrust-corrected APY:** Delegator APY adjusted for vtrust. Low vtrust validators receive a penalty.

**Position Sizing:**

| Market condition    | Max position size | When to use |
|--------------------|-------------------|-------------|
| Normal              | pool × 5%         | Stable conditions, no exit signals active |
| Stressed/Uncertain  | pool × 2%         | Exit signals mixed or vtrust < 0.5 |

Never exit more than 20% of your position in a single 360-block window (slippage control). Stagger exits to keep earning emissions throughout.

---

### vtrust: Validator Consensus Health

vtrust is an on-chain metric measuring how aligned a validator's weight assignments are with the subnet's consensus. Sourced directly from the metagraph.

| vtrust range | Meaning | Action |
|-------------|---------|--------|
| ≥ 0.7       | High consensus — well-aligned | Preferred. Full APY reliable. |
| 0.3 – 0.7   | Moderate — some divergence | Monitor. Discounted APY. |
| < 0.3 ⚠    | Severely misaligned | Avoid or exit. 50% APY penalty + immediate exit override. |

---

### Smart Money: Validator Consensus

- **Data source:** Each epoch, the top 30 validators (by alpha_rank) are queried for per-subnet stake positions.
- **Signal threshold:** Parabolic Score ≥ 45 AND at least 2 top validators staked (min 10 TAO each).
- **Validator scoring:** alpha_rank 40% / network dominance 30% / breadth 20% / alpha stake activity 10%. Tier 1 = composite ≥ 70.

| Badge | Meaning | Action |
|-------|---------|--------|
| ◈ 3v (purple) | ≥ 3 top validators staked | High-conviction setup. Check entry gates. |
| ◇ 2v (yellow) | 2 top validators staked | Watch. Not strong enough to act alone. |
| — | No signal | Score alone drives conviction. |

---

### Smart Money Rotation: Enter / Exit Signals

Each epoch, validator stake deltas are bucketed per (validator, subnet) pair. Events classified as entering (>20% increase) or exiting (>20% reduction over 3 epochs).

| Leaderboard indicator | Meaning |
|----------------------|---------|
| ▲N entering | N top validators increasing stake — confirming entry thesis |
| ▼N ⚠ exiting | N top validators reducing stake — Tier 1 exit trigger, begin staged exit |

> When SubnetDetail shows the red EXIT SIGNAL banner, 2+ Tier 1 validators are reducing stake. Begin staged exit immediately — do not wait for price confirmation.

---

### The 3-Layer Staking Framework

Entry is only the beginning. The framework governs how you operate once staked.

#### Layer 1 — Subnet Selection (weekly)

Pre-filter: Parabolic Score ≥ 55 + Flow component ≥ 60. Then rank by composite:

| Metric | Weight |
|--------|--------|
| Net TAO inflow trend (7d + 30d) | 30% |
| Flow EMA slope | 20% |
| Alpha price vs flow-implied value | 15% |
| AMM pool depth (TAO side) | 15% |
| Validator count + Nakamoto coefficient | 10% |
| Subnet age + emission consistency | 10% |

Hard disqualifiers: net outflows 2+ consecutive weeks / alpha >3× 90d MA / pool depth <10× position size / emissions declining YoY.

#### Layer 2 — Validator Optimization (~72 min cadence)

Switch when: dividends below subnet median 2+ tempos / vtrust declining 3+ tempos / rank hits 0 / stake growing faster than emissions sustain.

Do NOT switch to: >35% of subnet stake / <14 tempos old / rank=0 in last 30 tempos / validator you just left (5-tempo cooldown).

#### Layer 3 — Exit Management (leading indicators only)

**Tier 1 — Start exit immediately when 2+ active:**
- Net weekly inflows decelerating 2+ consecutive weeks
- Flow EMA slope turning negative
- Alpha price >2× flow-implied value
- T1 validators reducing own stake

**Tier 2 — Accelerate if already exiting:**
- Root weight declining
- Emissions per tempo dropping
- AMM pool depth (TAO side) declining

**Exit sizing:**

| Signal combination | Exit size |
|-------------------|-----------|
| 2× Tier 1 | 25% |
| 3× Tier 1 | 50% total |
| 3× Tier 1 + 1 Tier 2 | 75% total |
| 3× Tier 1 + 2 Tier 2 | Full exit |

---

### Price-Side Exit: Trail-25

A price-based trailing stop runs in parallel with the 3-layer framework. Whichever fires first wins.

| Strategy | Net P&L | Win% |
|---------|---------|------|
| Trail-25 ← selected | +42.8% | 62% |
| No-TP1 (ride to 4×) | +45.7% | 54% |
| Trail-20 (too tight) | +35.1% | 59% |

**Stop rules:**
1. **Initial stop loss:** Price drops 15% from entry. Hard floor, non-negotiable.
2. **Trailing stop:** 25% below the highest price seen. Follows price up, never comes back down.
3. **Pool exit:** TAO reserve exceeds 150k. Amplification edge is gone — exit regardless of trailing stop.

> **Target state (contextual trail):** Widens when daily yield >0.1% (carry pays to hold), tightens when smart money exiting or vtrust decaying, overrides to immediate exit when vtrust <0.3. Trail range becomes 10–35% dynamic vs fixed 25%.

---

### How All Signals Connect

| Signal | Role in framework |
|--------|------------------|
| Parabolic Score ≥ 55 | Layer 1 pre-filter for subnet entry |
| Flow component ≥ 60 | Confirms flow EMA is positive at entry |
| Flow EMA slope ↑ | Confirms acceleration — size up |
| Flow EMA slope → negative | Tier 1 exit trigger (~5d median before price peak) |
| Consensus signal ◈ (T1 validators staked) | Confirms entry, size up |
| vtrust < 0.3 | Quality penalty + immediate exit override |
| Rotation ▲N entering | Confirms active accumulation — hold |
| Rotation ▼N ⚠ exiting | Tier 1 exit trigger — begin staged exit |
| Trail-25 stop hit | Price-side exit — whichever fires first wins |
| Pool > 150k TAO | Edge is gone — exit regardless of other signals |

---

### Limitations & Honest Caveats

- **56 weekly checkpoints total.** ~14 months of history. Calibration will improve as history accumulates.
- **Bull market validation period.** Oct 2025 – Jan 2026 was a crypto bull run. Absolute Sharpe will be lower in bear markets. Relative outperformance vs the subnet universe holds across regimes.
- **No slippage or execution costs in backtest.** Assumes entry/exit at pool spot price. Your own transaction moves the price — especially in small pools.
- **No position sizing in backtest.** Equal-weight top-10 is the assumption. Concentration and sizing remain your decision.
- **vtrust data is recent.** Metagraph data only available from pipeline's live history forward. Not retroactive.
- **Unstaking rate limit.** 1 unstake per 360 blocks (~72 min). Real exit constraint is AMM slippage on large positions — not time. Start with 1 TAO test positions to calibrate thresholds before scaling.
- **Regime dependency.** Trained and validated in dTAO's first 14 months. Structural changes to Bittensor's emission mechanics could shift which signals matter.

---

## Architecture

```
TaoStats API  ──→  Python Pipeline  ──→  PostgreSQL
(every 72 min)     (Docker container)    (13+ tables)
                         ↓
              415-day backfill complete (Feb 2025 → now)
                         ↓
              Scoring engine: parabolic scores (0-100)
              Validator scorer: 200 validators per epoch
              Consensus detector: T1 validator overlap
              Rotation detector: entering/exiting signals
              Flow EMA + vtrust: yield intelligence
                         ↓
              FastAPI + React dashboard (live)
```

| Layer | Technology | Role |
|-------|-----------|------|
| Database | PostgreSQL 16 | Stores all snapshots, scores, signals |
| Pipeline | Python 3.11 + APScheduler | Polls TaoStats API every epoch |
| API | FastAPI | Serves all frontend data |
| Frontend | React + Vite + Tailwind | Dashboard interface |
| Data source | TaoStats REST API | Pool snapshots, validator data, metagraph |

---

## Project Structure

```
Tao_Fund/
├── src/
│   ├── config.py                        # Pydantic settings (env vars)
│   ├── scoring_engine.py                # Main scoring engine entry point
│   │
│   ├── api_clients/
│   │   ├── taostats.py                  # TaoStats REST client (rate-limited, paginated)
│   │   ├── subtensor.py                 # Bittensor subtensor client
│   │   └── substrate_rpc.py             # Substrate RPC client (archive queries)
│   │
│   ├── api/                             # FastAPI backend
│   │   ├── main.py
│   │   ├── schemas.py
│   │   └── routers/
│   │       ├── subnets.py               # /subnets, /subnets/{netuid}/*, /leaderboard
│   │       ├── validators.py            # /validators, /smart-money
│   │       └── health.py
│   │
│   ├── db/
│   │   ├── models.py                    # All SQLAlchemy table definitions
│   │   ├── connection.py                # Session factory
│   │   ├── init.sql                     # PostgreSQL init
│   │   └── migrate_phase*.py            # Schema migrations (phases 3–9)
│   │
│   ├── pipeline/
│   │   ├── orchestrator.py              # Full epoch pull — runs all steps in order
│   │   ├── ingestion.py                 # One ingest function per table
│   │   ├── scheduler.py                 # APScheduler loop (every 4320s)
│   │   ├── validator_ingest.py          # Top-30 validator stake positions per subnet
│   │   ├── metagraph_ingest.py          # vtrust + metagraph data per subnet
│   │   ├── backfill.py                  # Historical backfill CLI
│   │   ├── emission_pool_backfill.py    # Pool history via emission endpoint workaround
│   │   └── pool_backfill_rpc.py         # (deprecated) Substrate RPC backfill attempt
│   │
│   ├── scoring/
│   │   ├── consensus_detector.py        # T1 validator overlap → consensus signals
│   │   ├── validator_scorer.py          # 200 validators scored per epoch
│   │   └── rotation_detector.py        # Entering/exiting events per validator/subnet
│   │
│   ├── backtest/
│   │   ├── backtest_vbt.py              # VectorBT Trail-25 simulation
│   │   ├── ema_signal_test.py           # 5-way EMA slope signal comparison
│   │   ├── hybrid_backtest.py           # A + N2 two-bucket hybrid strategy
│   │   ├── setup_explorer.py            # 14-setup grid search (A–N2)
│   │   ├── lag_analysis.py              # Empirical flow→price lag analysis
│   │   ├── weight_optimizer.py          # Scoring weight grid search
│   │   ├── strategy_optimizer.py        # Exit strategy parameter search
│   │   ├── trade_simulator.py           # Trade simulation utilities
│   │   ├── evaluator.py                 # Metrics: Sharpe, PF, win rate
│   │   └── runner.py                    # Backtest runner CLI
│   │
│   └── data/
│       └── subnet_descriptions.json     # Static subnet metadata
│
├── frontend/                            # React + Vite + Tailwind + recharts
│   └── src/
│       ├── pages/
│       │   ├── Leaderboard.tsx          # Main leaderboard with all signal columns
│       │   ├── SubnetDetail.tsx         # Per-subnet: charts, yield, consensus, rotation
│       │   ├── Validators.tsx           # Smart money page
│       │   └── Documentation.tsx        # In-app docs
│       └── components/
│           ├── ScoreBadge.tsx
│           ├── ColHeader.tsx
│           └── PctChange.tsx
│
├── tests/
├── docs/
│   └── api_documentation.md             # TaoStats field mapping reference
├── docker-compose.yml                   # postgres + pipeline + api services
├── Dockerfile.pipeline
├── Dockerfile.api
├── requirements.txt
├── .env                                 # API keys + DB password (not in git)
└── .env.example
```

---

## Database Tables

| Table | Description |
|-------|-------------|
| `subnets` | Reference: all 129 subnets |
| `validators` | Reference: all known validators |
| `subnet_pool_snapshots` | AMM reserves, alpha price, net flows 24h/7d/30d, slippage |
| `subnet_emission_snapshots` | TAO emission per subnet per epoch |
| `deregistration_snapshots` | Deregistration risk rank per subnet |
| `validator_stake_snapshots` | Validator global stake (root network) |
| `validator_weight_snapshots` | Weight vectors (source → target subnet) |
| `validator_emission_snapshots` | Per-validator emission/yield |
| `coldkey_distribution_snapshots` | Stake concentration per subnet (daily) |
| `metagraph_snapshots` | vtrust, trust, rank, consensus per validator per subnet |
| `subnet_scores` | Computed parabolic scores + flow EMA + vtrust |
| `validator_scores` | Validator quality scores |
| `consensus_signals` | Validator overlap/convergence signals |
| `validator_rotation_signals` | Entering/exiting events per validator per subnet |
| `pipeline_runs` | Run log (status, rows inserted, errors) |

---

## Quick Start

### Prerequisites

- Docker Desktop
- TaoStats API key (free at taostats.io — register two for live + backfill)

### Setup

```bash
# 1. Copy and fill in env vars
cp .env.example .env
# Edit .env: set POSTGRES_PASSWORD, TAOSTATS_API_KEY, TAOSTATS_API_KEY_BACKFILL

# 2. Start Postgres first, wait for it to be healthy (~10s)
docker compose up -d postgres

# 3. Start the pipeline (creates tables, runs first epoch pull, then polls every 72 min)
docker compose up -d pipeline

# 4. Verify it's working
docker logs tao_pipeline --tail 30
```

### Run historical backfill

Run in a tmux/screen session — takes ~48h at free tier rate limits.

```bash
# Full backfill (dTAO launch → today)
docker exec tao_pipeline sh -c "python -m src.pipeline.backfill > /app/logs/backfill.log 2>&1 &"

# Watch progress
docker exec tao_pipeline tail -f /app/logs/backfill.log

# Resume from a checkpoint date
docker exec tao_pipeline python -m src.pipeline.backfill --from-date 2025-08-01

# Dry run to verify API connectivity
docker exec tao_pipeline python -m src.pipeline.backfill --from-date 2025-02-14 --to-date 2025-02-15 --dry-run
```

### Verify data

```bash
docker exec -it tao_postgres psql -U tao -d tao_fund -c "
  SELECT
    (SELECT COUNT(*) FROM subnets) AS subnets,
    (SELECT COUNT(*) FROM subnet_pool_snapshots) AS pool_snapshots,
    (SELECT COUNT(*) FROM validator_weight_snapshots) AS weight_rows,
    (SELECT COUNT(*) FROM pipeline_runs WHERE status = 'success') AS successful_runs;
"
```

### Common commands

```bash
docker compose down          # Stop everything
docker compose up -d         # Start everything
docker logs tao_pipeline --tail 50  # Check live pipeline logs
docker exec tao_pipeline ps aux     # Check both processes running
```

### Database connection

```
From host:        postgresql://tao:<password>@localhost:5432/tao_fund
From containers:  postgresql://tao:<password>@postgres:5432/tao_fund
```

---

## Environment Variables

| Variable | Description |
|----------|-------------|
| `POSTGRES_PASSWORD` | PostgreSQL password |
| `POSTGRES_USER` | PostgreSQL user (default: `tao`) |
| `POSTGRES_DB` | Database name (default: `tao_fund`) |
| `TAOSTATS_API_KEY` | Primary key — live pipeline (72 min polling) |
| `TAOSTATS_API_KEY_BACKFILL` | Second key — historical backfill only |
| `POLL_INTERVAL_SECONDS` | Epoch poll interval (default: `4320`) |
| `LOG_LEVEL` | Logging level (default: `INFO`) |

---

## Live Pipeline — What Gets Collected Each Epoch

```
129  subnet pool snapshots    (reserves, price, net flows, slippage)
200  subnet emission rows     (TAO allocation per subnet)
128  deregistration rows      (pruning risk rank)
200  validator references     (upserted)
200  validator stake rows     (global/root network stakes)
200  validator weight rows    (weight vectors)
200  validator emission rows  (per-validator yield)
  0  coldkey distribution     (runs once daily at UTC 00:00–02:00)
─────
1386 total rows per epoch
```

---

## API Rate Limits

TaoStats free tier: **5 req/min, 10k req/month**

- Live pipeline: ~8 calls/epoch × 20 epochs/day ≈ 160 calls/day
- Backfill: ~3 calls/day × 415 days ≈ 1,245 calls total
- Both use separate API keys to avoid sharing rate budget

See `docs/api_documentation.md` for confirmed endpoint field mappings and known API quirks.
