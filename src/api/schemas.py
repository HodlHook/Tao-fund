"""Pydantic response models for the TAO Fund API."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel


class SubnetScore(BaseModel):
    netuid: int
    name: str | None
    parabolic_score: float
    flow_score: float
    liquidity_score: float
    quality_score: float
    rank: int | None
    scored_at: datetime
    # Phase 4
    emission_yield_30d: float | None = None
    flow_ema_30d: float | None = None
    flow_ema_slope: float | None = None
    # Phase 5
    vtrust_avg: float | None = None
    vtrust_median: float | None = None
    metagraph_validators: int | None = None
    metagraph_miners: int | None = None
    # Phase 7
    smart_money_exiting: int | None = None


class PoolState(BaseModel):
    block_number: int
    tao_reserve: float | None
    alpha_reserve: float | None
    alpha_price_tao: float | None
    slippage_1k_tao: float | None


class ValidatorInfo(BaseModel):
    hotkey: str
    name: str | None
    alpha_rank: int | None
    dominance: float | None


class ConsensusInfo(BaseModel):
    validator_count: int
    signal_strength: float
    aggregate_conviction: float
    validators: list[ValidatorInfo]
    detected_at: str | None


class SubnetSummary(BaseModel):
    netuid: int
    name: str | None
    parabolic_score: float
    flow_score: float
    liquidity_score: float
    quality_score: float
    rank: int | None
    # Current pool state
    tao_reserve: float | None
    alpha_price_tao: float | None
    # Price momentum
    price_change_7d: float | None
    price_change_30d: float | None
    scored_at: datetime
    # Phase 3: consensus signal (null if none)
    consensus: ConsensusInfo | None = None
    # Phase 4: staking yield
    emission_yield_7d: float | None = None
    emission_yield_30d: float | None = None
    yield_adjusted_score: float | None = None
    # Phase 4: Taoflow EMA
    flow_ema_30d: float | None = None    # smoothed net TAO inflow (TAO/day)
    flow_ema_slope: float | None = None  # positive = inflows accelerating
    # Phase 5: vtrust
    vtrust_avg: float | None = None      # mean validator_trust (0-1); null = not yet fetched
    # Phase 7: smart money rotation
    smart_money_exiting: int | None = None  # count of top-30 validators reducing stake
    sm_entering: int = 0                    # count entering in last 3 epochs
    sm_exiting: int = 0                     # count exiting in last 3 epochs
    # Entry signal streak: days since subnet first crossed all entry thresholds in current streak
    # 0 = crossed threshold today, None = not currently qualifying
    entry_signal_days: int | None = None    # Setup A streak (parabolic≥55, flow≥60, 30d flat)
    entry_signal_days_b: int | None = None  # Setup B streak (parabolic≥50, flow≥60, no flat gate)


class DeregistrationInfo(BaseModel):
    rank: int | None           # 1 = most at risk, total_subnets = safest
    total_subnets: int | None
    safety_pct: float | None   # rank / total_subnets * 100


class SubnetMeta(BaseModel):
    registration_timestamp: datetime | None
    active_validators: int | None
    active_miners: int | None
    active_keys: int | None
    tempo: int | None
    immunity_period: int | None
    registration_cost_tao: float | None
    description: str | None
    category: str | None
    github_url: str | None
    website_url: str | None
    discord_url: str | None = None
    twitter_url: str | None = None


class SubnetNote(BaseModel):
    id: int
    netuid: int
    content: str
    created_at: datetime
    updated_at: datetime


class SubnetNoteCreate(BaseModel):
    content: str


class SubnetNoteUpdate(BaseModel):
    content: str


class SubnetDetail(BaseModel):
    netuid: int
    name: str | None
    owner_hotkey: str | None
    latest_score: SubnetScore | None
    latest_pool: PoolState | None
    deregistration: DeregistrationInfo | None = None
    meta: SubnetMeta | None = None


class ScorePoint(BaseModel):
    block_number: int
    date: str
    parabolic_score: float
    flow_score: float
    liquidity_score: float
    quality_score: float


class PricePoint(BaseModel):
    block_number: int
    date: str
    tao_reserve: float | None
    alpha_price_tao: float | None


class LeaderboardResponse(BaseModel):
    subnets: list[SubnetSummary]
    total: int


class HealthResponse(BaseModel):
    status: str
    db: str
    latest_block: int | None
    latest_scored_at: str | None


class SubnetValidatorYield(BaseModel):
    """One validator's yield info for a specific subnet."""
    hotkey: str
    name: str | None
    alpha_rank: int | None
    composite_score: float | None
    tier: int | None
    take: float | None
    stake_tao: float | None
    delegator_apy: float | None          # subnet_apy × (1 - take)
    vtrust: float | None = None          # validator_trust from metagraph
    vtrust_corrected_apy: float | None = None  # delegator_apy × vtrust


class SubnetYield(BaseModel):
    """Yield summary for a subnet + ranked list of validators to stake with."""
    netuid: int
    name: str | None
    subnet_apy_7d: float | None
    subnet_apy_30d: float | None
    yield_adjusted_score: float | None
    validators: list[SubnetValidatorYield]


class ValidatorSummary(BaseModel):
    hotkey: str
    name: str | None
    alpha_rank: int | None
    root_rank: int | None
    active_subnets: int | None
    dominance: float | None
    global_alpha_stake_tao: float | None
    composite_score: float | None
    tier: int | None
    scored_at: datetime | None
    position_count: int
    new_positions_7d: int
    new_positions_24h: int
    weighted_7d_return: float | None


class ValidatorPosition(BaseModel):
    netuid: int
    name: str | None
    stake_tao: float | None
    parabolic_score: float | None
    price_change_7d: float | None
    price_change_30d: float | None
    alpha_price_tao: float | None
    first_seen: datetime | None
    is_new_7d: bool
    is_new_24h: bool


class ValidatorsResponse(BaseModel):
    validators: list[ValidatorSummary]
    total: int


class FlowPoint(BaseModel):
    date: str
    block_number: int
    daily_flow: float | None   # tao_reserve delta vs prior day (TAO)
    flow_ema: float | None     # 30-day half-life EMA of daily_flow


class RotationEvent(BaseModel):
    """One validator entering or exiting a subnet."""
    validator_hotkey: str
    name: str | None
    alpha_rank: int | None
    direction: str             # 'entering' | 'exiting'
    stake_tao: float | None
    prev_stake_tao: float | None
    delta_tao: float | None
    delta_pct: float | None    # percent change, e.g. -55.6
    epoch_block: int
    detected_at: str


class RotationSummary(BaseModel):
    """Rotation signals for one subnet."""
    netuid: int
    name: str | None
    entering: list[RotationEvent]
    exiting: list[RotationEvent]
    smart_money_exiting: int    # count of alpha_rank ≤ 30 validators exiting in last 3 epochs
    exit_signal: bool           # True when smart_money_exiting >= 2


class BacktestSummary(BaseModel):
    period_start: str
    period_end: str
    checkpoints: int
    top_n: int
    return_7d_top: float | None
    return_7d_rest: float | None
    return_30d_top: float | None
    return_30d_rest: float | None
    return_60d_top: float | None
    return_60d_rest: float | None
    sharpe_7d: float | None
    sharpe_30d: float | None
    alpha_30d: float | None
    hit_rate_30d: float | None
    spearman_30d: float | None
    best_call: dict[str, Any] | None


class TrailPoint(BaseModel):
    date: str
    stop: float


class BacktestTradeOut(BaseModel):
    id: int
    strategy: str
    entry_date: str
    exit_date: str | None
    entry_price: float
    exit_price: float | None
    size_tao: float
    pnl: float | None
    return_pct: float | None
    status: str
    realized_tao: float | None = None
    remaining_alpha_qty: float | None = None
    partial_take_profit: bool | None = None
    partial_take_profit_date: str | None = None
    partial_take_profit_price: float | None = None
    trail_series: list[TrailPoint]


class BacktestSubnetPositionSummary(BaseModel):
    netuid: int
    name: str | None
    total_invested_tao: float
    open_invested_tao: float
    total_pnl_tao: float
    roi_pct: float | None
    trade_count: int
    closed_count: int
    win_count: int
    win_rate_pct: float | None
    avg_return_pct: float | None
    strategies: list[str]


class BacktestPositionProfit(BaseModel):
    id: int
    netuid: int
    name: str | None
    strategy: str
    entry_date: str
    exit_date: str | None
    size_tao: float
    pnl_tao: float | None
    return_pct: float | None
    status: str


class BacktestStrategySummary(BaseModel):
    strategy: str
    trades: int
    closed_trades: int
    open_trades: int
    total_invested_tao: float
    total_pnl_tao: float
    closed_pnl_tao: float
    open_pnl_tao: float
    roi_pct: float | None
    win_rate_pct: float | None
    median_return_pct: float | None
    profit_factor: float | None
    top1_share_pct: float | None
    pnl_ex_top1_tao: float
    pnl_ex_top5_tao: float
    approved_core: bool
    gate_failures: list[str]


class BacktestPortfolioResponse(BaseModel):
    scenario: str
    cap_return: float | None
    total_subnets: int
    total_positions: int
    total_invested_tao: float
    open_invested_tao: float
    total_pnl_tao: float
    roi_pct: float | None
    strategy_summaries: list[BacktestStrategySummary]
    subnet_summaries: list[BacktestSubnetPositionSummary]
    positions: list[BacktestPositionProfit]


class FloorPoint(BaseModel):
    date: str
    floor: float   # 20% of 90-day rolling ATH


class ScannerSignal(BaseModel):
    netuid: int
    name: str | None
    price: float
    pool_tao: float
    pchg7: float | None       # 7-day price change %
    rchg7: float | None       # 7-day pool change %
    range30: float | None     # 30-day price range %
    price_pct_of_ath: float | None  # % above EMA floor (C1 metric — not literally ATH)
    parabolic_score: float | None
    flow_score: float | None
    signals: list[str]        # e.g. ["C", "C1"]
    days_active: int | None = None  # consecutive days criteria have been met; 0 = fired today


class ScannerDryRunStrategySummary(BaseModel):
    strategy: str
    signals: int
    already_open: int
    would_insert: int
    blocked_by_risk: int
    required_tao: float


class ScannerDryRunCandidate(BaseModel):
    netuid: int
    name: str | None
    strategy: str
    scanner_label: str
    entry_price: float
    size_tao: float
    already_open: bool
    would_insert: bool
    risk_status: str
    risk_reason: str | None
    approval_required: bool
    open_trade_id: int | None
    open_entry_date: str | None
    open_pnl_tao: float | None
    pchg7: float | None
    rchg7: float | None
    range30: float | None
    price_pct_of_ath: float | None
    parabolic_score: float | None
    flow_score: float | None
    score_slope: float | None
    days_active: int | None = None


class ScannerDryRunResponse(BaseModel):
    total_signal_rows: int
    already_open_rows: int
    would_insert_rows: int
    blocked_by_risk_rows: int
    required_tao: float
    open_tao: float
    risk_passed: bool
    risk_messages: list[str]
    limits: dict[str, float | int]
    by_strategy: list[ScannerDryRunStrategySummary]
    candidates: list[ScannerDryRunCandidate]


class ExecutionLedgerEntry(BaseModel):
    id: int
    trade_id: int | None
    strategy: str
    netuid: int
    action: str
    status: str
    requested_size_tao: float | None
    requested_price: float | None
    filled_size_tao: float | None
    filled_price: float | None
    operator: str | None
    approval_note: str | None
    tx_hash: str | None
    error_message: str | None
    event_payload: dict[str, Any] | None
    created_at: datetime
    updated_at: datetime


class ExecutionLedgerSummary(BaseModel):
    wallet_execution_enabled: bool
    total_events: int
    by_status: dict[str, int]
    by_action: dict[str, int]
    pending_reconciliation: int
    orphaned_trade_refs: int
    real_fill_events: int
    warnings: list[str]


class ExecutionLedgerResponse(BaseModel):
    summary: ExecutionLedgerSummary
    entries: list[ExecutionLedgerEntry]


class ExecutionActionRequest(BaseModel):
    operator: str
    note: str | None = None


class ExecutionProposalResponse(BaseModel):
    created: int
    skipped: int
    message: str


class ExecutionActionResponse(BaseModel):
    id: int
    status: str
    trade_id: int | None = None
    message: str


class ParityStatusResponse(BaseModel):
    passed: bool
    days_checked: int
    expected_signals: int
    matched_signals: int
    missing_signals: int
    extra_signals: int
    failed_days: int


class ChartResponse(BaseModel):
    netuid: int
    name: str | None
    price_series: list[PricePoint]
    trades: list[BacktestTradeOut]
    c1_floor_series: list[FloorPoint] = []
