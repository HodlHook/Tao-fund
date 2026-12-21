"""
Ingestion layer: pulls from TaoStats (+ optionally subtensor) and
writes raw snapshot rows to the database.

Design:
  - One function per raw table.
  - Each function is idempotent: uses INSERT ... ON CONFLICT DO NOTHING so
    re-running the same epoch is safe.
  - Returns count of rows inserted.
  - Does NOT compute any derived metrics — that is the scoring engine's job.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

import json
from pathlib import Path

from src.db.models import (
    ColdkeyDistributionSnapshot,
    DeregistrationSnapshot,
    Subnet,
    SubnetEmissionSnapshot,
    SubnetPoolSnapshot,
    SubnetRegCostSnapshot,
    Validator,
    ValidatorEmissionSnapshot,
    ValidatorStakeSnapshot,
    ValidatorWeightSnapshot,
)

# Static subnet descriptions JSON (loaded once at module import)
_DESCRIPTIONS_PATH = Path(__file__).parent.parent / "data" / "subnet_descriptions.json"
try:
    _SUBNET_DESCRIPTIONS: dict[str, dict] = json.loads(_DESCRIPTIONS_PATH.read_text())
except Exception:
    _SUBNET_DESCRIPTIONS = {}

log = logging.getLogger(__name__)

_RAO_PER_TAO = 1_000_000_000


def _tao(rao: Any) -> float | None:
    """Convert RAO (int) to TAO (float). Returns None if value is None."""
    if rao is None:
        return None
    return float(rao) / _RAO_PER_TAO


def _f(val: Any) -> float | None:
    return None if val is None else float(val)


def _i(val: Any) -> int | None:
    return None if val is None else int(val)


def _addr(val: Any) -> str | None:
    """
    Extract a Bittensor SS58 address string.
    TaoStats returns addresses as either a plain string OR a dict:
      {"ss58": "5E2LP6...", "hex": "0x56a9..."}
    We always want the ss58 string.
    """
    if val is None:
        return None
    if isinstance(val, dict):
        return val.get("ss58") or val.get("hex")
    return str(val)


# ─────────────────────────────────────────────────────────────────────────────
# Subnet reference
# ─────────────────────────────────────────────────────────────────────────────

def upsert_subnets(session: Session, rows: list[dict]) -> int:
    """
    Insert or update subnet reference rows.
    TaoStats subnet list fields (expected): netuid, name, owner_hotkey, owner_coldkey
    """
    if not rows:
        return 0
    count = 0
    now = datetime.now(timezone.utc)
    for r in rows:
        netuid = _i(r.get("netuid"))
        if netuid is None:
            continue
        stmt = (
            pg_insert(Subnet)
            .values(
                netuid=netuid,
                name=r.get("name") or r.get("subnet_name"),
                owner_hotkey=r.get("owner") or r.get("owner_hotkey"),
                owner_coldkey=r.get("owner_coldkey"),
                first_seen_at=now,
                updated_at=now,
            )
            .on_conflict_do_update(
                index_elements=["netuid"],
                set_={
                    "name": r.get("name") or r.get("subnet_name"),
                    "owner_hotkey": r.get("owner") or r.get("owner_hotkey"),
                    "owner_coldkey": r.get("owner_coldkey"),
                    "updated_at": now,
                },
            )
        )
        session.execute(stmt)
        count += 1
    return count


# ─────────────────────────────────────────────────────────────────────────────
# Validator reference
# ─────────────────────────────────────────────────────────────────────────────

def upsert_validators(session: Session, rows: list[dict]) -> int:
    """
    Insert or update validator reference rows.
    TaoStats validator list fields: hotkey, coldkey, name (optional)
    Phase 3: also saves alpha_rank, dominance, active_subnets, global_alpha_stake_tao.
    """
    if not rows:
        return 0
    count = 0
    now = datetime.now(timezone.utc)
    for r in rows:
        hotkey = _addr(r.get("hotkey"))
        if not hotkey:
            continue

        # Phase 3 ranking fields (present in /api/dtao/validator/latest/v1)
        alpha_rank = _i(r.get("alpha_rank"))
        root_rank = _i(r.get("root_rank"))
        active_subnets = _i(r.get("active_subnets"))
        dominance = _f(r.get("dominance"))
        # global_alpha_stake_as_tao is already in RAO (string) — convert to TAO
        global_alpha_stake_tao = _tao(r.get("global_alpha_stake_as_tao"))
        take = _f(r.get("take"))

        stmt = (
            pg_insert(Validator)
            .values(
                hotkey=hotkey,
                coldkey=_addr(r.get("coldkey")),
                name=r.get("name") or r.get("validator_name"),
                alpha_rank=alpha_rank,
                root_rank=root_rank,
                active_subnets=active_subnets,
                dominance=dominance,
                global_alpha_stake_tao=global_alpha_stake_tao,
                take=take,
                first_seen_at=now,
                updated_at=now,
            )
            .on_conflict_do_update(
                index_elements=["hotkey"],
                set_={
                    "coldkey": _addr(r.get("coldkey")),
                    "name": r.get("name") or r.get("validator_name"),
                    "alpha_rank": alpha_rank,
                    "root_rank": root_rank,
                    "active_subnets": active_subnets,
                    "dominance": dominance,
                    "global_alpha_stake_tao": global_alpha_stake_tao,
                    "take": take,
                    "updated_at": now,
                },
            )
        )
        session.execute(stmt)
        count += 1
    return count


# ─────────────────────────────────────────────────────────────────────────────
# Pool snapshots
# ─────────────────────────────────────────────────────────────────────────────

def _amm_slippage(tao_reserve: float | None, trade_size: float) -> float | None:
    """
    Price impact for a buy of `trade_size` TAO into a pool with `tao_reserve`.
    Formula from constant-product AMM: impact = trade / (reserve + trade)
    """
    if tao_reserve is None or tao_reserve <= 0:
        return None
    return trade_size / (tao_reserve + trade_size)


def ingest_pool_snapshots(session: Session, rows: list[dict]) -> int:
    """
    Ingest pool state rows from TaoStats /api/dtao/pool/latest/v1
    or /api/dtao/pool/history/v1.

    Expected TaoStats fields (may vary by endpoint version):
      netuid, block_number, tao_in (tao reserve), alpha_in (alpha reserve),
      price, market_cap, net_tao_24h, net_tao_7d, net_tao_30d, root_proportion,
      total_volume, alpha_outstanding
    """
    if not rows:
        return 0

    count = 0
    now = datetime.now(timezone.utc)

    for r in rows:
        netuid = _i(r.get("netuid"))
        block = _i(r.get("block_number") or r.get("block"))
        if netuid is None or block is None:
            log.debug("Skipping pool row missing netuid/block: %s", r)
            continue

        # TaoStats actual field names (confirmed from API response):
        #   total_tao     → TAO reserve (in RAO)
        #   alpha_in_pool → alpha reserve (in RAO)
        #   total_alpha   → total alpha outstanding (in RAO)
        #   price         → alpha price in TAO (dimensionless ratio, NOT RAO)
        #   market_cap    → market cap (in RAO)
        #   liquidity     → total pool liquidity (in RAO)
        #   root_prop     → root emission proportion
        # Net TAO flows are NOT provided by the API — computed by scoring engine
        # from consecutive tao_reserve deltas.
        tao_reserve = _tao(
            r.get("total_tao") or r.get("tao_in") or r.get("tao_reserve")
        )
        alpha_reserve = _tao(
            r.get("alpha_in_pool") or r.get("total_alpha") or r.get("alpha_in")
        )
        alpha_price = _f(r.get("price") or r.get("alpha_price"))
        market_cap = _tao(r.get("market_cap") or r.get("marketcap"))
        alpha_outstanding = _tao(r.get("total_alpha") or r.get("alpha_outstanding"))
        total_liquidity = _tao(r.get("liquidity") or r.get("total_liquidity"))
        # 24h net flow: buy volume - sell volume (both in RAO → convert to TAO)
        buy_24h = _tao(r.get("tao_buy_volume_24_hr") or r.get("tao_buy_24h"))
        sell_24h = _tao(r.get("tao_sell_volume_24_hr") or r.get("tao_sell_24h"))
        net_24h = (buy_24h - sell_24h) if (buy_24h is not None and sell_24h is not None) else None
        net_7d  = None  # not provided by API as flow; use price_change_7d instead
        net_30d = None
        # TaoStats pre-computed price changes (always present, even for new subnets)
        price_change_7d  = _f(r.get("price_change_1_week")  or r.get("price_change_7d"))
        price_change_30d = _f(r.get("price_change_1_month") or r.get("price_change_30d"))
        root_prop = _f(r.get("root_prop") or r.get("root_proportion"))

        stmt = (
            pg_insert(SubnetPoolSnapshot)
            .values(
                netuid=netuid,
                block_number=block,
                epoch_number=_i(r.get("epoch") or r.get("epoch_number")),
                tao_reserve=tao_reserve,
                alpha_reserve=alpha_reserve,
                alpha_price_tao=alpha_price,
                alpha_outstanding=alpha_outstanding,
                market_cap_tao=market_cap,
                total_liquidity_tao=total_liquidity,
                net_tao_flow_24h=net_24h,
                net_tao_flow_7d=net_7d,
                net_tao_flow_30d=net_30d,
                price_change_7d=price_change_7d,
                price_change_30d=price_change_30d,
                root_prop=root_prop,
                slippage_1k_tao=_amm_slippage(tao_reserve, 1_000),
                slippage_10k_tao=_amm_slippage(tao_reserve, 10_000),
                fetched_at=now,
            )
            .on_conflict_do_nothing(constraint="uq_pool_netuid_block")
        )
        session.execute(stmt)
        count += 1

    return count


# ─────────────────────────────────────────────────────────────────────────────
# Emission snapshots
# ─────────────────────────────────────────────────────────────────────────────

def ingest_subnet_emissions(
    session: Session,
    rows: list[dict],
    pool_rows: list[dict] | None = None,
) -> int:
    """
    Ingest per-subnet emission rows.

    In Bittensor dTAO, each subnet's actual emission is proportional to its
    TAO pool size:
        emission_share   = subnet_tao_reserve / sum_all_tao_reserves
        emission_tao     = total_network_emission × emission_share
        emission_per_day = emission_tao × 20 epochs/day

    The TaoStats API returns a flat equal-share allocation (1 TAO per subnet)
    which is meaningless in dTAO. We override it using pool_rows if provided.
    If pool_rows is absent, we fall back to the flat API value (data is wrong
    but preserved for backward compatibility).
    """
    if not rows:
        return 0

    count = 0
    now = datetime.now(timezone.utc)

    # Build tao_reserve lookup from pool data for dTAO-correct emission
    tao_reserve_map: dict[int, float] = {}
    if pool_rows:
        for pr in pool_rows:
            nid = _i(pr.get("netuid"))
            tao = _tao(
                pr.get("total_tao") or pr.get("tao_in") or pr.get("tao_reserve")
            )
            if nid is not None and tao is not None and tao > 0:
                tao_reserve_map[nid] = tao

    total_tao_all_subnets = sum(tao_reserve_map.values()) if tao_reserve_map else 0.0

    # Total network emission per epoch: derive from API or use standard Bittensor rate
    # Bittensor emits 1 TAO per block × 360 blocks/tempo = 360 TAO/tempo
    # The API total_alpha_rewards field gives us the actual epoch total.
    total_alpha_rewards_rao = sum(
        int(r.get("alpha_rewards", 0) or r.get("emission", 0) or 0) for r in rows
    )
    total_network_emission_tao = _tao(total_alpha_rewards_rao) if total_alpha_rewards_rao else None

    # If total_network_emission is implausibly flat (all subnets returning 1 TAO),
    # fall back to 360 TAO/tempo as a better approximation.
    if total_network_emission_tao is not None and total_network_emission_tao < 10:
        # API is returning per-subnet value, not network total — use standard rate
        total_network_emission_tao = 360.0  # 1 TAO/block × 360 blocks/tempo

    for r in rows:
        netuid = _i(r.get("netuid"))
        block = _i(r.get("block_number") or r.get("block"))
        if netuid is None or block is None:
            continue

        if tao_reserve_map and total_tao_all_subnets > 0 and netuid in tao_reserve_map:
            # dTAO-correct: emission proportional to pool share
            share = tao_reserve_map[netuid] / total_tao_all_subnets
            emission_tao = (total_network_emission_tao or 360.0) * share
            emission_per_day = emission_tao * 20
        else:
            # Fallback: use raw API value (flat / incorrect for dTAO, but all we have)
            emission_rao = _i(
                r.get("alpha_rewards") or r.get("emission") or r.get("emission_tao")
            )
            emission_tao = _tao(emission_rao)
            emission_per_day = (emission_tao * 20) if emission_tao is not None else None
            share = (
                (tao_reserve_map.get(netuid, 0) / total_tao_all_subnets)
                if total_tao_all_subnets > 0
                else _f(r.get("emission_share"))
            )

        stmt = (
            pg_insert(SubnetEmissionSnapshot)
            .values(
                netuid=netuid,
                block_number=block,
                epoch_number=_i(r.get("epoch") or r.get("epoch_number")),
                emission_tao=emission_tao,
                emission_tao_per_day=emission_per_day,
                emission_share=share,
                total_network_emission_tao=total_network_emission_tao,
                validator_count=_i(r.get("validator_count") or r.get("validators")),
                miner_count=_i(r.get("miner_count") or r.get("miners")),
                fetched_at=now,
            )
            .on_conflict_do_update(
                constraint="uq_emission_netuid_block",
                set_={
                    "emission_tao":             emission_tao,
                    "emission_tao_per_day":     emission_per_day,
                    "emission_share":           share,
                    "total_network_emission_tao": total_network_emission_tao,
                    "fetched_at":               now,
                },
            )
        )
        session.execute(stmt)
        count += 1

    return count


# ─────────────────────────────────────────────────────────────────────────────
# Deregistration risk
# ─────────────────────────────────────────────────────────────────────────────

def ingest_deregistration_ranks(
    session: Session, rows: list[dict], block_number: int
) -> int:
    """
    Ingest deregistration risk ranking snapshot.
    TaoStats fields: netuid, pruning_rank (or rank/position), registration_cost (in RAO)
    """
    if not rows:
        return 0

    count = 0
    now = datetime.now(timezone.utc)
    total = len(rows)

    for r in rows:
        netuid = _i(r.get("netuid"))
        if netuid is None:
            continue

        stmt = (
            pg_insert(DeregistrationSnapshot)
            .values(
                netuid=netuid,
                block_number=block_number,
                deregistration_rank=_i(
                    r.get("pruning_rank") or r.get("rank") or r.get("position")
                ),
                total_subnets=total,
                registration_cost_tao=_tao(
                    r.get("registration_cost") or r.get("reg_cost")
                ),
                fetched_at=now,
            )
            .on_conflict_do_nothing(constraint="uq_dereg_netuid_block")
        )
        session.execute(stmt)
        count += 1

    return count


# ─────────────────────────────────────────────────────────────────────────────
# Coldkey distribution (stake concentration)
# ─────────────────────────────────────────────────────────────────────────────

def ingest_coldkey_distribution(
    session: Session, rows: list[dict], block_number: int
) -> int:
    """
    Ingest coldkey stake distribution for one subnet snapshot.
    TaoStats fields: netuid, coldkey, stake (in RAO), validator_count

    We compute stake_share from the rows passed in (total for this netuid).
    """
    if not rows:
        return 0

    count = 0
    now = datetime.now(timezone.utc)

    # Group by netuid to compute per-netuid totals for stake_share
    totals_by_netuid: dict[int, float] = {}
    for r in rows:
        netuid = _i(r.get("netuid"))
        if netuid is None:
            continue
        stake = _tao(r.get("stake") or r.get("stake_tao")) or 0.0
        totals_by_netuid[netuid] = totals_by_netuid.get(netuid, 0.0) + stake

    for r in rows:
        netuid = _i(r.get("netuid"))
        coldkey = _addr(r.get("coldkey"))
        if netuid is None or not coldkey:
            continue

        stake_tao = _tao(r.get("stake") or r.get("stake_tao"))
        total = totals_by_netuid.get(netuid, 0.0)
        share = (stake_tao / total) if stake_tao and total > 0 else None

        stmt = (
            pg_insert(ColdkeyDistributionSnapshot)
            .values(
                netuid=netuid,
                coldkey=coldkey,
                block_number=block_number,
                stake_tao=stake_tao,
                stake_share=share,
                validator_count=_i(r.get("validator_count") or r.get("validators")),
                fetched_at=now,
            )
            .on_conflict_do_nothing(constraint="uq_ckd_netuid_ck_block")
        )
        session.execute(stmt)
        count += 1

    return count


# ─────────────────────────────────────────────────────────────────────────────
# Validator stake snapshots
# ─────────────────────────────────────────────────────────────────────────────

def ingest_validator_stakes(session: Session, rows: list[dict]) -> int:
    """
    Ingest validator stake snapshots.
    TaoStats fields: hotkey, coldkey, netuid, block_number, stake, rank, trust, active
    """
    if not rows:
        return 0

    count = 0
    now = datetime.now(timezone.utc)

    # Ensure all hotkeys exist (upsert_validators is called first in orchestrator
    # but this guards against any ordering edge cases).
    unique_hotkeys = {_addr(r.get("hotkey")) for r in rows} - {None}
    for hk in unique_hotkeys:
        stmt = (
            pg_insert(Validator)
            .values(hotkey=hk, first_seen_at=now, updated_at=now)
            .on_conflict_do_nothing(index_elements=["hotkey"])
        )
        session.execute(stmt)

    for r in rows:
        hotkey = _addr(r.get("hotkey"))
        block = _i(r.get("block_number") or r.get("block"))
        if not hotkey or block is None:
            continue

        # The validator/latest endpoint is global (cross-subnet).
        # We store under netuid=0 (root) using the global stake fields.
        netuid = _i(r.get("netuid")) if r.get("netuid") is not None else 0

        # Field aliases — endpoint uses RAO integers in string form
        stake_rao = (
            r.get("root_stake")
            or r.get("global_weighted_stake")
            or r.get("stake")
        )
        delegated_rao = (
            r.get("global_alpha_stake_as_tao")
            or r.get("delegated_stake")
        )

        stmt = (
            pg_insert(ValidatorStakeSnapshot)
            .values(
                validator_hotkey=hotkey,
                netuid=netuid,
                block_number=block,
                epoch_number=_i(r.get("epoch") or r.get("epoch_number")),
                stake_tao=_tao(stake_rao),
                delegated_stake_tao=_tao(delegated_rao),
                self_stake_tao=_tao(r.get("self_stake") or r.get("own_stake")),
                rank=_i(r.get("rank") or r.get("root_rank")),
                trust=_f(r.get("trust") or r.get("dominance")),
                is_active=bool(r.get("active", True)),
                fetched_at=now,
            )
            .on_conflict_do_nothing(constraint="uq_vs_hotkey_netuid_block")
        )
        session.execute(stmt)
        count += 1

    return count


# ─────────────────────────────────────────────────────────────────────────────
# Validator emission snapshots
# ─────────────────────────────────────────────────────────────────────────────

def ingest_validator_emissions(session: Session, rows: list[dict]) -> int:
    """
    Ingest per-validator emission rows.
    TaoStats fields: hotkey, netuid, block_number, emission (RAO), yield
    """
    if not rows:
        return 0

    count = 0
    now = datetime.now(timezone.utc)

    # Auto-upsert hotkeys not yet in validators table (metrics endpoint covers
    # more validators than the validator list page 1).
    unique_hotkeys = {_addr(r.get("hotkey")) for r in rows} - {None}
    for hk in unique_hotkeys:
        stmt = (
            pg_insert(Validator)
            .values(hotkey=hk, first_seen_at=now, updated_at=now)
            .on_conflict_do_nothing(index_elements=["hotkey"])
        )
        session.execute(stmt)

    for r in rows:
        hotkey = _addr(r.get("hotkey"))
        netuid = _i(r.get("netuid"))
        block = _i(r.get("block_number") or r.get("block"))
        if not hotkey or netuid is None or block is None:
            continue

        emission_tao = _tao(r.get("emission") or r.get("emission_tao"))

        stmt = (
            pg_insert(ValidatorEmissionSnapshot)
            .values(
                validator_hotkey=hotkey,
                netuid=netuid,
                block_number=block,
                epoch_number=_i(r.get("epoch") or r.get("epoch_number")),
                emission_tao=emission_tao,
                emission_yield=_f(r.get("yield") or r.get("apy") or r.get("apr")),
                fetched_at=now,
            )
            .on_conflict_do_nothing(constraint="uq_ve_hotkey_netuid_block")
        )
        session.execute(stmt)
        count += 1

    return count


# ─────────────────────────────────────────────────────────────────────────────
# Validator weight snapshots
# ─────────────────────────────────────────────────────────────────────────────

def ingest_validator_weights(session: Session, rows: list[dict]) -> int:
    """
    Ingest validator weight vectors.
    TaoStats fields: hotkey, source_netuid (or netuid), target_netuid, block_number,
    weight (normalised float or u16 0-65535)
    """
    if not rows:
        return 0

    count = 0
    now = datetime.now(timezone.utc)

    # Auto-upsert any hotkeys not yet in the validators table.
    # The weights endpoint can return validators beyond page 1 of the validator
    # list, so we ensure the FK constraint is satisfied before inserting weights.
    unique_hotkeys = {_addr(r.get("hotkey")) for r in rows} - {None}
    for hk in unique_hotkeys:
        stmt = (
            pg_insert(Validator)
            .values(hotkey=hk, first_seen_at=now, updated_at=now)
            .on_conflict_do_nothing(index_elements=["hotkey"])
        )
        session.execute(stmt)

    for r in rows:
        hotkey = _addr(r.get("hotkey"))
        block = _i(r.get("block_number") or r.get("block"))
        source_netuid = _i(r.get("source_netuid") or r.get("netuid"))
        target_netuid = _i(r.get("target_netuid") or r.get("uid"))
        if not hotkey or block is None or source_netuid is None or target_netuid is None:
            continue

        # Weight may be u16 (0-65535) or already normalised (0-1)
        raw_weight = r.get("weight") or r.get("weight_normalised")
        if raw_weight is not None:
            w = float(raw_weight)
            weight_normalised = w / 65535.0 if w > 1.0 else w
        else:
            weight_normalised = None

        # weight_tao requires stake — left for scoring engine to join
        stmt = (
            pg_insert(ValidatorWeightSnapshot)
            .values(
                validator_hotkey=hotkey,
                source_netuid=source_netuid,
                target_netuid=target_netuid,
                block_number=block,
                epoch_number=_i(r.get("epoch") or r.get("epoch_number")),
                weight_normalised=weight_normalised,
                weight_tao=_f(r.get("weight_tao")),
                fetched_at=now,
            )
            .on_conflict_do_nothing(constraint="uq_vw_hotkey_src_tgt_block")
        )
        session.execute(stmt)
        count += 1

    return count


# ─────────────────────────────────────────────────────────────────────────────
# Subnet on-chain metadata (Phase 5)
# ─────────────────────────────────────────────────────────────────────────────

def ingest_subnet_meta(session: Session, rows: list[dict]) -> int:
    """
    Update subnets table with on-chain metadata from TaoStats /api/subnet/latest/v1.
    Also seeds static description/github/category from the curated JSON.

    Fields used: netuid, active_validators, active_miners, active_keys,
    tempo, immunity_period, registration_cost (RAO), registration_timestamp
    """
    from sqlalchemy import text as sa_text
    from dateutil import parser as dateparser

    if not rows:
        return 0

    count = 0
    now = datetime.now(timezone.utc)

    for r in rows:
        netuid = _i(r.get("netuid"))
        if netuid is None or netuid == 0:
            continue

        reg_ts = None
        ts_raw = r.get("registration_timestamp") or r.get("registered_at")
        if ts_raw:
            try:
                reg_ts = dateparser.parse(ts_raw) if isinstance(ts_raw, str) else ts_raw
            except Exception:
                pass

        reg_cost_rao = r.get("registration_cost") or r.get("neuron_registration_cost")
        reg_cost_tao = _tao(reg_cost_rao)

        # Static description from curated JSON
        desc_info = _SUBNET_DESCRIPTIONS.get(str(netuid), {})

        update_fields: dict = {
            "active_validators": _i(r.get("active_validators")),
            "active_miners": _i(r.get("active_miners")),
            "active_keys": _i(r.get("active_keys")),
            "tempo": _i(r.get("tempo")),
            "immunity_period": _i(r.get("immunity_period")),
            "meta_updated_at": now,
        }
        if reg_cost_tao is not None:
            update_fields["registration_cost_tao"] = reg_cost_tao
        if reg_ts:
            update_fields["registration_timestamp"] = reg_ts

        # Seed description/github/website/discord/category from TaoStats API
        # TaoStats returns these fields on the /api/subnet/latest/v1 endpoint.
        # Fall back to the curated static JSON for any gaps.
        api_github  = r.get("github_url") or r.get("github") or r.get("github_link")
        api_website = r.get("website_url") or r.get("website") or r.get("website_link")
        api_discord = r.get("discord_url") or r.get("discord") or r.get("discord_link") or r.get("discord_server")
        api_twitter = r.get("twitter_url") or r.get("twitter") or r.get("twitter_link") or r.get("x_url")
        api_desc    = r.get("description") or r.get("subnet_description")
        api_category= r.get("category") or r.get("subnet_category")

        github  = api_github  or desc_info.get("github")  or desc_info.get("github_url")
        website = api_website or desc_info.get("website") or desc_info.get("website_url")
        discord = api_discord or desc_info.get("discord") or desc_info.get("discord_url")
        twitter = api_twitter or desc_info.get("twitter") or desc_info.get("twitter_url")
        desc    = api_desc    or desc_info.get("description")
        category= api_category or desc_info.get("category")

        if desc:
            update_fields["description"] = desc
        if github:
            update_fields["github_url"] = github
        if website:
            update_fields["website_url"] = website
        if discord:
            update_fields["discord_url"] = discord
        if twitter:
            update_fields["twitter_url"] = twitter
        if category:
            update_fields["category"] = category

        # Build parameterised UPDATE
        non_null = {k: v for k, v in update_fields.items() if v is not None}
        if not non_null:
            continue

        set_clause = ", ".join(f"{k} = :{k}" for k in non_null)
        params = {**non_null, "netuid": netuid}
        session.execute(
            sa_text(f"UPDATE subnets SET {set_clause} WHERE netuid = :netuid"),
            params,
        )

        # ── Phase 8: snapshot reg cost per epoch ──────────────────────────
        block_num = _i(r.get("block_number"))
        if block_num and reg_cost_tao is not None:
            neuron_cost_raw = r.get("neuron_registration_cost")
            neuron_cost_tao = _tao(neuron_cost_raw)
            reg_snap = (
                pg_insert(SubnetRegCostSnapshot)
                .values(
                    netuid=netuid,
                    block_number=block_num,
                    reg_cost_tao=reg_cost_tao,
                    neuron_cost_tao=neuron_cost_tao,
                    fetched_at=now,
                )
                .on_conflict_do_nothing(constraint="uq_regcost_netuid_block")
            )
            session.execute(reg_snap)

        # ── Phase 8: backfill 7d/30d TAO flow into latest pool snapshot ───
        flow_7d  = _tao(r.get("net_flow_7_days"))
        flow_30d = _tao(r.get("net_flow_30_days"))
        if (flow_7d is not None or flow_30d is not None) and block_num:
            updates: dict[str, Any] = {}
            if flow_7d  is not None: updates["net_tao_flow_7d"]  = flow_7d
            if flow_30d is not None: updates["net_tao_flow_30d"] = flow_30d
            if updates:
                set_cl = ", ".join(f"{k} = :{k}" for k in updates)
                session.execute(
                    sa_text(f"""
                        UPDATE subnet_pool_snapshots
                        SET {set_cl}
                        WHERE id = (
                            SELECT id FROM subnet_pool_snapshots
                            WHERE netuid = :netuid
                            ORDER BY block_number DESC LIMIT 1
                        )
                    """),
                    {**updates, "netuid": netuid},
                )

        count += 1

    log.info("Subnet metadata updated for %d subnets", count)
    return count
