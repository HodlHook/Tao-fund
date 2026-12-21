# TaoStats API — Field Mapping Documentation

**Base URL:** `https://api.taostats.io`  
**Auth:** `Authorization: <api_key>` header  
**Free tier:** 5 req/min, 10k req/month

---

## CRITICAL: Always Test Field Names Before Backfilling

The TaoStats API response field names **do not match intuitive names** and are not always documented.
Before running any backfill or batch operation, fetch 1 row and print all keys.

```bash
source .env && curl -s "<ENDPOINT>?limit=1&page=1" \
  -H "Authorization: $TAOSTATS_API_KEY" | python3 -c \
  "import json,sys; d=json.load(sys.stdin); print(json.dumps(list(d['data'][0].keys()), indent=2))"
```

**Lesson learned the hard way:** We ran a full 415-day backfill with wrong field mappings.
Every `tao_reserve`, `alpha_reserve`, `emission_tao` was NULL because we guessed field names
like `tao_in`, `alpha_in`, `emission` — none of which exist. Had to delete all rows and re-run.
Cost: ~4 hours of wasted API calls.

---

## Confirmed Endpoints

### 1. Pool Latest — `/api/dtao/pool/latest/v1`

**Purpose:** Current AMM pool state for all subnets (1 page = all 129 subnets)

```bash
curl "https://api.taostats.io/api/dtao/pool/latest/v1?limit=1&page=1" \
  -H "Authorization: $TAOSTATS_API_KEY"
```

**Actual response fields:**
```
netuid, block_number, timestamp, name, symbol,
market_cap, liquidity, total_tao, total_alpha, alpha_in_pool,
alpha_staked, price, root_prop, rank, startup_mode,
protocol_provided_tao, user_provided_tao,
protocol_provided_alpha, user_provided_alpha,
enabled_user_liquidity, swap_v3_initialized,
alpha_sqrt_price, liquidity_raw, current_tick,
fee_global_alpha, fee_global_tao, fee_rate,
market_cap_change_1_day, price_change_1_hour,
price_change_1_day, price_change_1_week, price_change_1_month,
tao_volume_24_hr, tao_buy_volume_24_hr, tao_sell_volume_24_hr,
alpha_volume_24_hr, alpha_buy_volume_24_hr, alpha_sell_volume_24_hr,
buys_24_hr, sells_24_hr, buyers_24_hr, sellers_24_hr,
seven_day_prices (array of {block_number, timestamp, price})
```

**Our field mapping:**
| Our DB column | API field | Notes |
|---|---|---|
| `tao_reserve` | `total_tao` | In RAO — divide by 1e9 for TAO |
| `alpha_reserve` | `alpha_in_pool` or `total_alpha` | In RAO |
| `alpha_price_tao` | `price` | Already a ratio (TAO/alpha), NOT RAO |
| `market_cap_tao` | `market_cap` | In RAO — divide by 1e9 |
| `total_liquidity_tao` | `liquidity` | In RAO — divide by 1e9 |
| `root_prop` | `root_prop` | Float, no conversion |
| `net_tao_flow_*` | **DOES NOT EXIST** | Computed from tao_reserve deltas |

**⚠️ Fields that DO NOT exist (don't look for them):**
- `tao_in`, `tao_reserve`, `reserve_tao` → use `total_tao`
- `alpha_in`, `alpha_reserve` → use `alpha_in_pool`
- `net_tao_24h`, `net_flow_24h`, `net_tao_7d`, `net_tao_30d` → not in API, compute from history

---

### 2. Pool History — `/api/dtao/pool/history/v1`

**Purpose:** Intended for historical pool snapshots.

**Same fields as Pool Latest** (confirmed — same schema).

**Parameters:**
- `start_date` / `end_date` — ISO date string (e.g. `2025-02-14`)
- `limit`, `page` — pagination

**🚨 CRITICAL BUG / LIMITATION DISCOVERED:**
The `start_date` / `end_date` parameters are **ignored** — the endpoint always returns
the current pool state regardless of the date requested.

Verified:
```bash
curl ".../pool/history/v1?start_date=2025-06-01&end_date=2025-06-01&limit=3"
# Returns block_number: 7902342  ← current block, NOT June 2025
```

**Consequence:** Historical pool data (tao_reserve over time) cannot be backfilled.
Flow scores in the scoring engine depend on tao_reserve deltas over 1d/7d/30d windows.
These will only populate from live pipeline data going forward:
- 7-day flow scores: available after 7 days of live collection
- 30-day flow scores: available after 30 days of live collection

**⚠️ Warning:** Without date/block filter, returns ALL history — 100+ pages per day.
Always cap at `max_pages=1`.

---

### 3. Subnet Emissions — `/api/dtao/subnet_emission/v1`

**Purpose:** Per-subnet emission data per epoch.

**Actual response fields:**
```
netuid, block_number, timestamp, name, symbol,
tao_in_pool, alpha_in_pool, alpha_rewards
```

**Our field mapping:**
| Our DB column | API field | Notes |
|---|---|---|
| `emission_tao` | `alpha_rewards` | In RAO — divide by 1e9 |
| `emission_share` | computed | `alpha_rewards / sum(all alpha_rewards)` |

**⚠️ Fields that DO NOT exist:**
- `emission`, `emission_tao` → use `alpha_rewards`
- `validator_count`, `miner_count` → not in this endpoint
- `emission_share` → must compute yourself

---

### 4. Validator List — `/api/dtao/validator/latest/v1`

**Purpose:** Current validator snapshot (global, not per-subnet).

**Confirmed working fields:**
```
hotkey {ss58, hex}, coldkey {ss58, hex}, name,
block_number, timestamp, rank, root_rank, alpha_rank,
active_subnets, global_nominators, take,
global_weighted_stake, root_stake, weighted_root_stake,
dominance, nominator_return_per_day, validator_return_per_day
```

**⚠️ Note:** Addresses come as `{"ss58": "5E2LP6...", "hex": "0x56a9..."}` dicts, not plain strings.
Always extract with `val.get("ss58") or val.get("hex")`.

**⚠️ Note:** No `netuid` field — this is global data, stored under `netuid=0` (root).

---

### 5. Validator Metrics — `/api/validator/metrics/latest/v1`

**Purpose:** Reward/emission data per validator.

**Parameters:** `limit`, `page`

---

### 6. Validator Weights — `/api/validator/weights/latest/v2`

**Purpose:** Weight vectors (which subnets validators are weighting).

**⚠️ Must use v2** — v1 returns 404.

**Parameters:**
- `block_start` / `block_end` — for historical range
- `netuid`, `hotkey` — optional filters

---

### 7. Deregistration Risk — `/api/subnet/pruning/latest/v1`

**Purpose:** Subnet deregistration risk ranking.

**Confirmed working fields:**
```
netuid, rank, position, registration_cost
```

---

### 8. Coldkey Stakes — `/api/dtao/stake_balance/latest/v1`

**Purpose:** Coldkey stake distribution per subnet.

**Parameters:**
- `netuid` — filter by subnet (required for backfill — without it returns all)
- `coldkey` — filter by specific address

---

## Pagination

All endpoints use this wrapper:
```json
{
  "data": [...],
  "pagination": {
    "current_page": 1,
    "total_pages": 42,
    "per_page": 200,
    "total_items": 8400
  }
}
```

Some endpoints also use `"results"` instead of `"data"` — handle both.

---

## Rate Limits

| Tier | Req/min | Req/month |
|------|---------|-----------|
| Free | 5 | 10,000 |

- 429 response includes `Retry-After` header (usually 60s)
- Our client paces at 0.08 RPS (~1 req/12s) to stay under limit
- Use two separate API keys: one for live pipeline, one for backfill

---

---

### 9. Stake Balance by Hotkey — `/api/dtao/stake_balance/latest/v1?hotkey=<ss58>`

**Purpose:** Returns all subnets a given validator hotkey is staked in, with per-coldkey balances.

**Parameters:**
- `hotkey` — ss58 address of the validator
- `netuid` — optional; filters to specific subnet
- `coldkey` — required only for `/history` variant

**Confirmed working fields (Phase 3):**
```
block_number, timestamp, hotkey_name,
hotkey {ss58, hex}, coldkey {ss58, hex},
netuid, subnet_rank, subnet_total_holders,
balance (alpha RAO — divide by 1e9 for alpha units),
balance_as_tao (TAO equivalent in RAO — divide by 1e9 for TAO)
```

**⚠️ Notes:**
- `balance` = alpha tokens staked (RAO, string)
- `balance_as_tao` = TAO value of those alpha tokens (RAO, string)
- Returns one row per (coldkey, netuid) combination — sum all coldkeys for total validator stake
- Cap `max_pages=4` to avoid 40k+ rows for validators with 100+ subnets (tao.bot style)
- History variant `/stake_balance/history/v1` requires BOTH coldkey AND hotkey AND netuid

**Phase 3 field mapping:**
| Our use | API field | Notes |
|---|---|---|
| Total TAO staked in subnet | Sum of `balance_as_tao` across coldkeys / 1e9 | |
| Which subnets validator is in | All unique `netuid` values | |

---

## Before Adding a New Endpoint

1. **Fetch 1 row and print all keys** (command at top of this file)
2. **Check units** — most numeric fields are in RAO (divide by 1e9 for TAO). `price` is an exception (already a ratio).
3. **Check address format** — hotkey/coldkey may come as `{ss58, hex}` dicts
4. **Test with max_pages=1** before running full pagination
5. **Document the confirmed field mapping in this file**
