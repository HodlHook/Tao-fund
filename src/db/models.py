"""
SQLAlchemy ORM models — one table per raw data type.

Design rules:
  - Store everything raw; do not pre-aggregate.
  - Every snapshot row carries (block_number, epoch_number, fetched_at).
  - Computed/scored columns live in separate tables written by the scoring engine.
  - All monetary amounts in TAO (rao stored as NUMERIC for precision).
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    JSON,
    Numeric,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


# ─────────────────────────────────────────────────────────────────────────────
# Reference / dimension tables
# ─────────────────────────────────────────────────────────────────────────────

class Subnet(Base):
    """
    Static reference for each subnet (netuid).
    Updated whenever the pipeline sees a new netuid or name change.
    Phase 5: extended with on-chain metadata from TaoStats subnet endpoint.
    """
    __tablename__ = "subnets"

    netuid: Mapped[int] = mapped_column(SmallInteger, primary_key=True)
    name: Mapped[str | None] = mapped_column(String(128))
    owner_hotkey: Mapped[str | None] = mapped_column(String(64))
    owner_coldkey: Mapped[str | None] = mapped_column(String(64))
    # When this subnet first appeared in our DB
    first_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=datetime.utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=datetime.utcnow, onupdate=datetime.utcnow
    )

    # On-chain metadata (from TaoStats /api/subnet/latest/v1)
    registration_timestamp: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    active_validators: Mapped[int | None] = mapped_column(SmallInteger)
    active_miners: Mapped[int | None] = mapped_column(SmallInteger)
    active_keys: Mapped[int | None] = mapped_column(SmallInteger)
    tempo: Mapped[int | None] = mapped_column(SmallInteger)
    immunity_period: Mapped[int | None] = mapped_column(Integer)
    registration_cost_tao: Mapped[float | None] = mapped_column(Numeric(36, 9))
    meta_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    # Curated narrative info (from static JSON / TaoStats API)
    github_url: Mapped[str | None] = mapped_column(String(256))
    website_url: Mapped[str | None] = mapped_column(String(256))
    discord_url: Mapped[str | None] = mapped_column(String(256))
    twitter_url: Mapped[str | None] = mapped_column(String(256))
    description: Mapped[str | None] = mapped_column(Text)
    category: Mapped[str | None] = mapped_column(String(64))

    pool_snapshots: Mapped[list[SubnetPoolSnapshot]] = relationship(back_populates="subnet")
    emission_snapshots: Mapped[list[SubnetEmissionSnapshot]] = relationship(back_populates="subnet")
    deregistration_snapshots: Mapped[list[DeregistrationSnapshot]] = relationship(back_populates="subnet")
    subnet_scores: Mapped[list[SubnetScore]] = relationship(back_populates="subnet")
    notes: Mapped[list[SubnetNote]] = relationship(back_populates="subnet", cascade="all, delete-orphan")


class Validator(Base):
    """
    Static reference for each validator (hotkey).
    A hotkey can appear in multiple subnets; tracked per-subnet in snapshots.
    Phase 3: extended with global ranking and alpha stake fields from TaoStats.
    """
    __tablename__ = "validators"

    hotkey: Mapped[str] = mapped_column(String(64), primary_key=True)
    coldkey: Mapped[str | None] = mapped_column(String(64), index=True)
    name: Mapped[str | None] = mapped_column(String(256))  # known names / labels

    # Phase 3 — global ranking fields (from /api/dtao/validator/latest/v1)
    alpha_rank: Mapped[int | None] = mapped_column(SmallInteger, index=True)
    root_rank: Mapped[int | None] = mapped_column(SmallInteger)
    active_subnets: Mapped[int | None] = mapped_column(SmallInteger)
    dominance: Mapped[float | None] = mapped_column(Numeric(10, 4))
    global_alpha_stake_tao: Mapped[float | None] = mapped_column(Numeric(36, 9))
    take: Mapped[float | None] = mapped_column(Numeric(10, 8))

    first_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=datetime.utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=datetime.utcnow, onupdate=datetime.utcnow
    )

    weight_snapshots: Mapped[list[ValidatorWeightSnapshot]] = relationship(back_populates="validator")
    stake_snapshots: Mapped[list[ValidatorStakeSnapshot]] = relationship(back_populates="validator")
    emission_snapshots: Mapped[list[ValidatorEmissionSnapshot]] = relationship(back_populates="validator")
    validator_scores: Mapped[list[ValidatorScore]] = relationship(back_populates="validator")


# ─────────────────────────────────────────────────────────────────────────────
# Raw snapshot tables  (one row per netuid per epoch)
# ─────────────────────────────────────────────────────────────────────────────

class SubnetPoolSnapshot(Base):
    """
    AMM pool state per subnet per epoch.
    Source: TaoStats /api/dtao/pool/latest/v1 (and /history equivalent).

    The AMM price identity:  alpha_price_tao = tao_reserve / alpha_reserve
    Net TAO flow comes from comparing consecutive tao_reserve values, adjusted
    for emissions added each epoch.
    """
    __tablename__ = "subnet_pool_snapshots"
    __table_args__ = (
        UniqueConstraint("netuid", "block_number", name="uq_pool_netuid_block"),
        Index("ix_pool_netuid_fetched", "netuid", "fetched_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    netuid: Mapped[int] = mapped_column(SmallInteger, ForeignKey("subnets.netuid"), index=True)
    block_number: Mapped[int] = mapped_column(BigInteger, index=True)
    epoch_number: Mapped[int | None] = mapped_column(BigInteger)

    # Core AMM reserves (TAO, 18-decimal rao stored as NUMERIC(36,9))
    tao_reserve: Mapped[float | None] = mapped_column(Numeric(36, 9))
    alpha_reserve: Mapped[float | None] = mapped_column(Numeric(36, 9))
    alpha_price_tao: Mapped[float | None] = mapped_column(Numeric(36, 18))

    # Supply / market
    alpha_outstanding: Mapped[float | None] = mapped_column(Numeric(36, 9))
    market_cap_tao: Mapped[float | None] = mapped_column(Numeric(36, 9))

    # Liquidity depth — total TAO across root + subnet pool
    total_liquidity_tao: Mapped[float | None] = mapped_column(Numeric(36, 9))

    # Net TAO flow 24h: buy_volume - sell_volume in TAO (from TaoStats pool endpoint)
    net_tao_flow_24h: Mapped[float | None] = mapped_column(Numeric(36, 9))
    net_tao_flow_7d: Mapped[float | None] = mapped_column(Numeric(36, 9))
    net_tao_flow_30d: Mapped[float | None] = mapped_column(Numeric(36, 9))

    # TaoStats pre-computed price changes (% — always available, even for new subnets)
    price_change_7d: Mapped[float | None] = mapped_column(Numeric(12, 6))
    price_change_30d: Mapped[float | None] = mapped_column(Numeric(12, 6))

    # Root proportion — how much of this epoch's root emission this subnet receives
    root_prop: Mapped[float | None] = mapped_column(Numeric(20, 18))

    # Slippage estimate for a reference trade size
    # Computed from AMM formula: price_impact = trade_size / (tao_reserve + trade_size)
    slippage_1k_tao: Mapped[float | None] = mapped_column(Numeric(10, 8))
    slippage_10k_tao: Mapped[float | None] = mapped_column(Numeric(10, 8))

    fetched_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=datetime.utcnow, index=True
    )

    subnet: Mapped[Subnet] = relationship(back_populates="pool_snapshots")


class SubnetEmissionSnapshot(Base):
    """
    Emission data per subnet per epoch.
    Source: TaoStats emission endpoints.
    """
    __tablename__ = "subnet_emission_snapshots"
    __table_args__ = (
        UniqueConstraint("netuid", "block_number", name="uq_emission_netuid_block"),
        Index("ix_emission_netuid_fetched", "netuid", "fetched_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    netuid: Mapped[int] = mapped_column(SmallInteger, ForeignKey("subnets.netuid"), index=True)
    block_number: Mapped[int] = mapped_column(BigInteger, index=True)
    epoch_number: Mapped[int | None] = mapped_column(BigInteger)

    # Raw emissions this epoch (in TAO)
    emission_tao: Mapped[float | None] = mapped_column(Numeric(36, 9))
    # Annualised: emission_tao * (365*24*60 / epoch_minutes)
    emission_tao_per_day: Mapped[float | None] = mapped_column(Numeric(36, 9))
    # This subnet's share of total network emissions
    emission_share: Mapped[float | None] = mapped_column(Numeric(10, 8))
    # Total network emission this epoch (useful for normalisation)
    total_network_emission_tao: Mapped[float | None] = mapped_column(Numeric(36, 9))

    # Validator / miner counts at time of snapshot
    validator_count: Mapped[int | None] = mapped_column(SmallInteger)
    miner_count: Mapped[int | None] = mapped_column(SmallInteger)

    fetched_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=datetime.utcnow
    )

    subnet: Mapped[Subnet] = relationship(back_populates="emission_snapshots")


class DeregistrationSnapshot(Base):
    """
    Subnet deregistration risk rank per epoch.
    Lower rank = closer to being deregistered.
    Source: TaoStats /api/dtao/subnet/deregistration/v1
    """
    __tablename__ = "deregistration_snapshots"
    __table_args__ = (
        UniqueConstraint("netuid", "block_number", name="uq_dereg_netuid_block"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    netuid: Mapped[int] = mapped_column(SmallInteger, ForeignKey("subnets.netuid"), index=True)
    block_number: Mapped[int] = mapped_column(BigInteger, index=True)

    # Rank among all subnets (1 = most at risk of deregistration)
    deregistration_rank: Mapped[int | None] = mapped_column(SmallInteger)
    # Total subnets in ranking at this snapshot (denominator for normalisation)
    total_subnets: Mapped[int | None] = mapped_column(SmallInteger)
    # TAO burn required to re-register (proxy for how contested the slot is)
    registration_cost_tao: Mapped[float | None] = mapped_column(Numeric(36, 9))

    fetched_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=datetime.utcnow, index=True
    )

    subnet: Mapped[Subnet] = relationship(back_populates="deregistration_snapshots")


class ColdkeyDistributionSnapshot(Base):
    """
    Stake concentration snapshot per subnet per epoch.
    One row per (netuid, coldkey, block_number) — captures the full distribution.
    Herfindahl index is computed by the scoring engine from these rows.
    Source: TaoStats coldkey / delegation endpoints.
    """
    __tablename__ = "coldkey_distribution_snapshots"
    __table_args__ = (
        UniqueConstraint("netuid", "coldkey", "block_number", name="uq_ckd_netuid_ck_block"),
        Index("ix_ckd_netuid_block", "netuid", "block_number"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    netuid: Mapped[int] = mapped_column(SmallInteger, index=True)
    coldkey: Mapped[str] = mapped_column(String(64), index=True)
    block_number: Mapped[int] = mapped_column(BigInteger, index=True)

    # TAO staked by this coldkey into this subnet (across all its validators)
    stake_tao: Mapped[float] = mapped_column(Numeric(36, 9))
    # This coldkey's share of total subnet stake at this block
    stake_share: Mapped[float | None] = mapped_column(Numeric(10, 8))
    # Number of validators this coldkey controls in this subnet
    validator_count: Mapped[int | None] = mapped_column(SmallInteger)

    fetched_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=datetime.utcnow
    )


# ─────────────────────────────────────────────────────────────────────────────
# Validator raw snapshots
# ─────────────────────────────────────────────────────────────────────────────

class ValidatorWeightSnapshot(Base):
    """
    Raw validator weight vector per subnet per epoch.
    One row per (validator_hotkey, target_netuid, source_netuid, block_number).

    'source_netuid' is the subnet where this validator is registered and sets weights.
    'target_netuid' is the subnet being weighted (in the root network, validators
     weight subnets; within a subnet, validators weight miners).

    Delta tracking: weight_delta = weight_tao - previous weight for same key pair.
    The scoring engine computes deltas from consecutive snapshots.
    """
    __tablename__ = "validator_weight_snapshots"
    __table_args__ = (
        UniqueConstraint(
            "validator_hotkey", "source_netuid", "target_netuid", "block_number",
            name="uq_vw_hotkey_src_tgt_block",
        ),
        Index("ix_vw_hotkey_block", "validator_hotkey", "block_number"),
        Index("ix_vw_target_netuid_block", "target_netuid", "block_number"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    validator_hotkey: Mapped[str] = mapped_column(
        String(64), ForeignKey("validators.hotkey"), index=True
    )
    source_netuid: Mapped[int] = mapped_column(SmallInteger, index=True)
    target_netuid: Mapped[int] = mapped_column(SmallInteger, index=True)
    block_number: Mapped[int] = mapped_column(BigInteger, index=True)
    epoch_number: Mapped[int | None] = mapped_column(BigInteger)

    # Normalised weight (0-1 or 0-65535 as u16; we store normalised float)
    weight_normalised: Mapped[float | None] = mapped_column(Numeric(10, 8))
    # Absolute stake-weighted influence (weight_normalised * validator_stake_tao)
    weight_tao: Mapped[float | None] = mapped_column(Numeric(36, 9))

    fetched_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=datetime.utcnow
    )

    validator: Mapped[Validator] = relationship(back_populates="weight_snapshots")


class ValidatorStakeSnapshot(Base):
    """
    Validator stake balance per subnet per epoch.
    Source: TaoStats /api/validator or subtensor metagraph.
    """
    __tablename__ = "validator_stake_snapshots"
    __table_args__ = (
        UniqueConstraint(
            "validator_hotkey", "netuid", "block_number",
            name="uq_vs_hotkey_netuid_block",
        ),
        Index("ix_vs_hotkey_block", "validator_hotkey", "block_number"),
        Index("ix_vs_netuid_block", "netuid", "block_number"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    validator_hotkey: Mapped[str] = mapped_column(
        String(64), ForeignKey("validators.hotkey"), index=True
    )
    netuid: Mapped[int] = mapped_column(SmallInteger, index=True)
    block_number: Mapped[int] = mapped_column(BigInteger, index=True)
    epoch_number: Mapped[int | None] = mapped_column(BigInteger)

    stake_tao: Mapped[float | None] = mapped_column(Numeric(36, 9))
    # Delegated stake from external coldkeys (separate from self-stake)
    delegated_stake_tao: Mapped[float | None] = mapped_column(Numeric(36, 9))
    # Validator's own stake
    self_stake_tao: Mapped[float | None] = mapped_column(Numeric(36, 9))
    # Validator rank within the subnet metagraph
    rank: Mapped[int | None] = mapped_column(SmallInteger)
    # Trust score as reported by the metagraph
    trust: Mapped[float | None] = mapped_column(Numeric(10, 8))
    # Whether validator is currently active / registered
    is_active: Mapped[bool | None] = mapped_column(Boolean)

    fetched_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=datetime.utcnow
    )

    validator: Mapped[Validator] = relationship(back_populates="stake_snapshots")


class ValidatorEmissionSnapshot(Base):
    """
    Emissions received by each validator per subnet per epoch.
    Source: TaoStats validator emission endpoints.
    """
    __tablename__ = "validator_emission_snapshots"
    __table_args__ = (
        UniqueConstraint(
            "validator_hotkey", "netuid", "block_number",
            name="uq_ve_hotkey_netuid_block",
        ),
        Index("ix_ve_hotkey_block", "validator_hotkey", "block_number"),
        Index("ix_ve_netuid_block", "netuid", "block_number"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    validator_hotkey: Mapped[str] = mapped_column(
        String(64), ForeignKey("validators.hotkey"), index=True
    )
    netuid: Mapped[int] = mapped_column(SmallInteger, index=True)
    block_number: Mapped[int] = mapped_column(BigInteger, index=True)
    epoch_number: Mapped[int | None] = mapped_column(BigInteger)

    # Emission received this epoch (TAO)
    emission_tao: Mapped[float | None] = mapped_column(Numeric(36, 9))
    # Annualised yield: emission_tao / stake_tao (computed by pipeline, not TaoStats)
    emission_yield: Mapped[float | None] = mapped_column(Numeric(10, 8))

    fetched_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=datetime.utcnow
    )

    validator: Mapped[Validator] = relationship(back_populates="emission_snapshots")


# ─────────────────────────────────────────────────────────────────────────────
# Scored output tables  (written by the scoring engine, not the pipeline)
# ─────────────────────────────────────────────────────────────────────────────

class SubnetScore(Base):
    """
    Per-subnet composite score per epoch.
    Written by scoring_engine.py after each ingestion cycle.
    """
    __tablename__ = "subnet_scores"
    __table_args__ = (
        UniqueConstraint("netuid", "block_number", name="uq_ss_netuid_block"),
        Index("ix_ss_netuid_scored_at", "netuid", "scored_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    netuid: Mapped[int] = mapped_column(SmallInteger, ForeignKey("subnets.netuid"), index=True)
    block_number: Mapped[int] = mapped_column(BigInteger, index=True)

    # Parabolic probability score (0-100) — the primary output
    parabolic_score: Mapped[float | None] = mapped_column(Numeric(6, 3))

    # Tier 1: Flow signals (40% weight)
    flow_score: Mapped[float | None] = mapped_column(Numeric(6, 3))
    flow_momentum: Mapped[float | None] = mapped_column(Numeric(6, 3))
    flow_acceleration: Mapped[float | None] = mapped_column(Numeric(6, 3))
    flow_sustainability: Mapped[float | None] = mapped_column(Numeric(6, 3))

    # Tier 2: Liquidity signals (35% weight)
    liquidity_score: Mapped[float | None] = mapped_column(Numeric(6, 3))
    size_premium: Mapped[float | None] = mapped_column(Numeric(6, 3))
    liquidity_trend: Mapped[float | None] = mapped_column(Numeric(6, 3))
    slippage_score: Mapped[float | None] = mapped_column(Numeric(6, 3))

    # Tier 3: Quality signals (25% weight)
    quality_score: Mapped[float | None] = mapped_column(Numeric(6, 3))
    emission_yield_score: Mapped[float | None] = mapped_column(Numeric(6, 3))
    momentum_score: Mapped[float | None] = mapped_column(Numeric(6, 3))
    concentration_penalty: Mapped[float | None] = mapped_column(Numeric(6, 3))
    deregistration_risk_score: Mapped[float | None] = mapped_column(Numeric(6, 3))

    # Risk adjustments (multiplicative discounts applied to final score)
    concentration_risk_flag: Mapped[bool] = mapped_column(Boolean, default=False)
    # Herfindahl index (0=perfectly distributed, 1=monopoly)
    herfindahl_index: Mapped[float | None] = mapped_column(Numeric(10, 8))

    # Phase 4 — Yield columns
    # Trailing annualised APY: avg(emission_tao_per_day) × 365 / tao_reserve × 100
    emission_yield_7d:  Mapped[float | None] = mapped_column(Numeric(10, 4))
    emission_yield_30d: Mapped[float | None] = mapped_column(Numeric(10, 4))
    # Parabolic score boosted by yield: parabolic × (1 + clip(apy_30d/100, 0, 0.5))
    yield_adjusted_score: Mapped[float | None] = mapped_column(Numeric(7, 3))
    # Taoflow EMA: 30-day half-life EMA of net_tao_flow_24h (TAO/day)
    flow_ema_30d:   Mapped[float | None] = mapped_column(Numeric(36, 9))
    # Rate of change: (ema_now - ema_7d_ago) / 7  — positive = accelerating inflows
    flow_ema_slope: Mapped[float | None] = mapped_column(Numeric(20, 9))

    # Phase 5 — Metagraph / vtrust
    # Mean and median validator_trust across all validators in this subnet
    vtrust_avg:    Mapped[float | None] = mapped_column(Numeric(8, 6))
    vtrust_median: Mapped[float | None] = mapped_column(Numeric(8, 6))
    # Number of active validators and miners at this epoch
    metagraph_validators: Mapped[int | None] = mapped_column(SmallInteger)
    metagraph_miners:     Mapped[int | None] = mapped_column(SmallInteger)

    # Phase 7 — Smart money rotation
    # Count of top-30 validators reducing stake >20% in last 3 epochs
    smart_money_exiting: Mapped[int | None] = mapped_column(SmallInteger)

    # Phase 8 — Registration cost trend
    # % change of current reg_cost vs 30d average (positive = rising demand)
    reg_cost_trend: Mapped[float | None] = mapped_column(Numeric(10, 4))

    # Rank among all subnets this epoch (1 = highest parabolic score)
    rank: Mapped[int | None] = mapped_column(SmallInteger)

    scored_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=datetime.utcnow, index=True
    )

    subnet: Mapped[Subnet] = relationship(back_populates="subnet_scores")


class ValidatorScore(Base):
    """
    Per-validator composite score per epoch.
    Written by scoring_engine.py after each ingestion cycle.
    """
    __tablename__ = "validator_scores"
    __table_args__ = (
        UniqueConstraint(
            "validator_hotkey", "netuid", "block_number",
            name="uq_vsc_hotkey_netuid_block",
        ),
        Index("ix_vsc_hotkey_scored_at", "validator_hotkey", "scored_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    validator_hotkey: Mapped[str] = mapped_column(
        String(64), ForeignKey("validators.hotkey"), index=True
    )
    netuid: Mapped[int] = mapped_column(SmallInteger, index=True)
    block_number: Mapped[int] = mapped_column(BigInteger, index=True)

    # Overall composite score (0-100)
    composite_score: Mapped[float | None] = mapped_column(Numeric(6, 3))
    # Tier (1=elite, 2=strong, 3=average, 4=weak) — set by scoring engine
    tier: Mapped[int | None] = mapped_column(SmallInteger)

    # Factor scores (weights: Perf 40%, Drawdown 25%, Timing 20%, SmartMoney 10%, Activity 5%)
    performance_score: Mapped[float | None] = mapped_column(Numeric(6, 3))
    drawdown_score: Mapped[float | None] = mapped_column(Numeric(6, 3))
    timing_score: Mapped[float | None] = mapped_column(Numeric(6, 3))
    smart_money_lag_score: Mapped[float | None] = mapped_column(Numeric(6, 3))
    activity_quality_score: Mapped[float | None] = mapped_column(Numeric(6, 3))

    # Sub-components stored for explainability
    emissions_per_stake: Mapped[float | None] = mapped_column(Numeric(20, 12))
    max_drawdown_depth: Mapped[float | None] = mapped_column(Numeric(10, 6))
    relative_conviction: Mapped[float | None] = mapped_column(Numeric(10, 8))
    # Days between validator weight increase and subsequent stake inflow
    smart_money_lag_days: Mapped[float | None] = mapped_column(Numeric(8, 2))

    scored_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=datetime.utcnow, index=True
    )

    validator: Mapped[Validator] = relationship(back_populates="validator_scores")


class ConsensusSignal(Base):
    """
    Validator overlap / convergence events.
    Written by the validator overlap detector (Phase 3).
    Exposed by FastAPI /signals endpoint.
    """
    __tablename__ = "consensus_signals"
    __table_args__ = (
        Index("ix_cs_netuid_detected_at", "netuid", "detected_at"),
        Index("ix_cs_detected_at", "detected_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    netuid: Mapped[int] = mapped_column(SmallInteger, index=True)
    # Block at which the signal was first detected
    block_number: Mapped[int] = mapped_column(BigInteger, index=True)

    # How many top-tier validators moved into this subnet within the 7-day window
    validator_count: Mapped[int] = mapped_column(SmallInteger)
    # JSON array of hotkeys involved: ["hotkey1", "hotkey2", ...]
    validator_hotkeys: Mapped[str] = mapped_column(Text)
    # Aggregate conviction: sum of conviction scores of participating validators
    aggregate_conviction: Mapped[float | None] = mapped_column(Numeric(10, 4))
    # Signal strength 0-100
    signal_strength: Mapped[float | None] = mapped_column(Numeric(6, 3))
    # Rolling window over which the convergence was measured (days)
    window_days: Mapped[int] = mapped_column(SmallInteger, default=7)

    detected_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=datetime.utcnow, index=True
    )


# ─────────────────────────────────────────────────────────────────────────────
# Phase 5 — Metagraph snapshots
# ─────────────────────────────────────────────────────────────────────────────

class MetagraphSnapshot(Base):
    """
    Per-neuron metagraph data per subnet per epoch.
    Source: TaoStats /api/metagraph/latest/v1?netuid=X

    One row per (netuid, uid, block_number).
    Validators have validator_permit=True; miners have it False.
    vtrust (validator_trust) is the key quality signal — high vtrust means the
    validator's weight assignments are consistent with the consensus.
    """
    __tablename__ = "metagraph_snapshots"
    __table_args__ = (
        UniqueConstraint("netuid", "uid", "block_number", name="uq_meta_netuid_uid_block"),
        Index("ix_meta_netuid_block", "netuid", "block_number"),
        Index("ix_meta_hotkey_block", "hotkey", "block_number"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    netuid: Mapped[int] = mapped_column(SmallInteger, index=True)
    uid: Mapped[int] = mapped_column(SmallInteger)
    hotkey: Mapped[str | None] = mapped_column(String(64), index=True)
    block_number: Mapped[int] = mapped_column(BigInteger, index=True)

    # Core metagraph signals (0-1 floats stored as NUMERIC(20,18))
    vtrust: Mapped[float | None] = mapped_column(Numeric(20, 18))   # validator_trust
    trust: Mapped[float | None] = mapped_column(Numeric(20, 18))    # miner trust
    consensus: Mapped[float | None] = mapped_column(Numeric(20, 18))
    incentive: Mapped[float | None] = mapped_column(Numeric(20, 18))
    dividends: Mapped[float | None] = mapped_column(Numeric(20, 18))

    # Status
    rank: Mapped[int | None] = mapped_column(SmallInteger)
    active: Mapped[bool | None] = mapped_column(Boolean)
    validator_permit: Mapped[bool | None] = mapped_column(Boolean)
    is_immune: Mapped[bool | None] = mapped_column(Boolean)

    # Emission / income (TAO equivalent)
    emission_tao: Mapped[float | None] = mapped_column(Numeric(20, 9))
    daily_validating_tao: Mapped[float | None] = mapped_column(Numeric(20, 9))

    fetched_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=datetime.utcnow, index=True
    )


# ─────────────────────────────────────────────────────────────────────────────
# Phase 8 — Registration cost snapshots
# ─────────────────────────────────────────────────────────────────────────────

class SubnetRegCostSnapshot(Base):
    """
    Per-subnet registration cost per epoch.
    reg_cost_tao  = subnet slot cost (TAO burned to claim/hold this subnet slot)
    neuron_cost_tao = per-neuron burn cost (TAO to register a miner/validator)
    Written by ingest_subnet_meta each epoch.
    """
    __tablename__ = "subnet_reg_cost_snapshots"
    __table_args__ = (
        UniqueConstraint("netuid", "block_number", name="uq_regcost_netuid_block"),
        Index("ix_regcost_netuid_block", "netuid", "block_number"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    netuid: Mapped[int] = mapped_column(SmallInteger, index=True)
    block_number: Mapped[int] = mapped_column(BigInteger, index=True)
    reg_cost_tao: Mapped[float | None] = mapped_column(Numeric(36, 9))
    neuron_cost_tao: Mapped[float | None] = mapped_column(Numeric(36, 9))
    fetched_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=datetime.utcnow
    )


# ─────────────────────────────────────────────────────────────────────────────
# Phase 7 — Rotation signals
# ─────────────────────────────────────────────────────────────────────────────

class _RotationSignal(Base):
    """
    One row per (validator, netuid, epoch_block) rotation event.
    Written by rotation_detector.py each epoch.
    direction: 'entering' | 'exiting'
    """
    __tablename__ = "validator_rotation_signals"
    __table_args__ = (
        UniqueConstraint(
            "validator_hotkey", "netuid", "epoch_block",
            name="uq_rotation_val_netuid_epoch",
        ),
        Index("ix_rot_netuid_epoch", "netuid", "epoch_block"),
        Index("ix_rot_hotkey_epoch", "validator_hotkey", "epoch_block"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    epoch_block: Mapped[int] = mapped_column(BigInteger, index=True)
    validator_hotkey: Mapped[str] = mapped_column(String(64), index=True)
    netuid: Mapped[int] = mapped_column(SmallInteger, index=True)
    direction: Mapped[str] = mapped_column(String(8))  # 'entering' | 'exiting'

    stake_tao: Mapped[float | None] = mapped_column(Numeric(36, 9))
    prev_stake_tao: Mapped[float | None] = mapped_column(Numeric(36, 9))
    delta_tao: Mapped[float | None] = mapped_column(Numeric(36, 9))
    delta_pct: Mapped[float | None] = mapped_column(Numeric(10, 4))  # percent, e.g. -55.6
    alpha_rank: Mapped[int | None] = mapped_column(SmallInteger)

    detected_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=datetime.utcnow, index=True
    )


# ─────────────────────────────────────────────────────────────────────────────
# Phase C — Backtest trades (Charts page)
# ─────────────────────────────────────────────────────────────────────────────

class BacktestTrade(Base):
    """
    One row per VectorBT trade, tagged by strategy bucket (A or N2).
    Populated by src/backtest/populate_trades.py from hybrid_backtest output.
    """
    __tablename__ = "backtest_trades"
    __table_args__ = (
        UniqueConstraint("strategy", "netuid", "entry_date", name="uq_bt_strategy_netuid_entry"),
        Index("ix_bt_netuid_entry", "netuid", "entry_date"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    strategy: Mapped[str] = mapped_column(String(8), nullable=False)
    netuid: Mapped[int] = mapped_column(SmallInteger, nullable=False, index=True)
    entry_date: Mapped[object] = mapped_column(Date, nullable=False)
    exit_date: Mapped[object | None] = mapped_column(Date)
    entry_price: Mapped[float] = mapped_column(Float, nullable=False)
    exit_price: Mapped[float | None] = mapped_column(Float)
    size_tao: Mapped[float] = mapped_column(Float, nullable=False)
    pnl: Mapped[float | None] = mapped_column(Float)
    return_pct: Mapped[float | None] = mapped_column(Float)
    status: Mapped[str] = mapped_column(String(8), nullable=False)
    realized_tao: Mapped[float | None] = mapped_column(Float, default=0.0)
    remaining_alpha_qty: Mapped[float | None] = mapped_column(Float)
    partial_take_profit: Mapped[bool] = mapped_column(Boolean, default=False)
    partial_take_profit_date: Mapped[object | None] = mapped_column(Date)
    partial_take_profit_price: Mapped[float | None] = mapped_column(Float)


class TradeExecutionLedger(Base):
    """
    Audit trail for operator-approved tracked inserts and future real order flow.

    No wallet execution is performed here; this table records intent, approval,
    submitted transactions, fills, retries, and failures when execution is added.
    """
    __tablename__ = "trade_execution_ledger"
    __table_args__ = (
        Index("ix_tel_status_created", "status", "created_at"),
        Index("ix_tel_trade_id", "trade_id"),
        Index("ix_tel_netuid_strategy", "netuid", "strategy"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    trade_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("backtest_trades.id", ondelete="SET NULL"),
        nullable=True,
    )
    strategy: Mapped[str] = mapped_column(String(8), nullable=False)
    netuid: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    action: Mapped[str] = mapped_column(String(24), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    requested_size_tao: Mapped[float | None] = mapped_column(Float)
    requested_price: Mapped[float | None] = mapped_column(Float)
    filled_size_tao: Mapped[float | None] = mapped_column(Float)
    filled_price: Mapped[float | None] = mapped_column(Float)
    operator: Mapped[str | None] = mapped_column(String(96))
    approval_note: Mapped[str | None] = mapped_column(Text)
    tx_hash: Mapped[str | None] = mapped_column(String(128))
    error_message: Mapped[str | None] = mapped_column(Text)
    event_payload: Mapped[dict | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=datetime.utcnow, index=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=datetime.utcnow, onupdate=datetime.utcnow
    )


# ─────────────────────────────────────────────────────────────────────────────
# Pipeline audit log
# ─────────────────────────────────────────────────────────────────────────────

class PipelineRun(Base):
    """
    One row per pipeline execution (epoch poll or backfill batch).
    Used to detect gaps, track latency, and resume failed backfills.
    """
    __tablename__ = "pipeline_runs"
    __table_args__ = (
        Index("ix_pr_run_type_started", "run_type", "started_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    # 'live' | 'backfill'
    run_type: Mapped[str] = mapped_column(String(16))
    # For backfill: the block range attempted
    from_block: Mapped[int | None] = mapped_column(BigInteger)
    to_block: Mapped[int | None] = mapped_column(BigInteger)
    # 'running' | 'success' | 'partial' | 'failed'
    status: Mapped[str] = mapped_column(String(16), default="running")
    rows_inserted: Mapped[int] = mapped_column(Integer, default=0)
    error_message: Mapped[str | None] = mapped_column(Text)

    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=datetime.utcnow, index=True
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


# ─────────────────────────────────────────────────────────────────────────────
# User notes
# ─────────────────────────────────────────────────────────────────────────────

class SubnetNote(Base):
    """Free-text notes attached to a subnet by the user."""
    __tablename__ = "subnet_notes"
    __table_args__ = (
        Index("ix_subnet_notes_netuid", "netuid", "created_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    netuid: Mapped[int] = mapped_column(
        SmallInteger, ForeignKey("subnets.netuid", ondelete="CASCADE"), nullable=False
    )
    content: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=datetime.utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=datetime.utcnow, onupdate=datetime.utcnow
    )

    subnet: Mapped[Subnet] = relationship(back_populates="notes")
