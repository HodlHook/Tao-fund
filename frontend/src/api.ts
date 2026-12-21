const BASE = import.meta.env.VITE_API_URL ?? "http://localhost:8000/api/v1";

export interface ValidatorInfo {
  hotkey: string;
  name: string | null;
  alpha_rank: number | null;
  dominance: number | null;
}

export interface ConsensusInfo {
  validator_count: number;
  signal_strength: number;
  aggregate_conviction: number;
  validators: ValidatorInfo[];
  detected_at: string | null;
}

export interface SubnetSummary {
  netuid: number;
  name: string | null;
  parabolic_score: number;
  flow_score: number;
  liquidity_score: number;
  quality_score: number;
  rank: number | null;
  tao_reserve: number | null;
  alpha_price_tao: number | null;
  price_change_7d: number | null;
  price_change_30d: number | null;
  scored_at: string;
  consensus: ConsensusInfo | null;
  emission_yield_7d: number | null;
  emission_yield_30d: number | null;
  yield_adjusted_score: number | null;
  flow_ema_30d: number | null;    // smoothed net TAO inflow (TAO/day)
  flow_ema_slope: number | null;  // positive = inflows accelerating
  vtrust_avg: number | null;      // mean validator_trust (0-1); null = not yet fetched
  smart_money_exiting: number | null;  // count of top-30 validators reducing stake
  sm_entering: number;
  sm_exiting: number;
  entry_signal_days: number | null;    // Setup A streak: days since parabolic≥55+flow≥60+30d flat crossed
  entry_signal_days_b: number | null;  // Setup B streak: days since parabolic≥50+flow≥60 crossed (no flat gate)
}

export interface SubnetValidatorYield {
  hotkey: string;
  name: string | null;
  alpha_rank: number | null;
  composite_score: number | null;
  tier: number | null;
  take: number | null;
  stake_tao: number | null;
  delegator_apy: number | null;
  vtrust: number | null;
  vtrust_corrected_apy: number | null;
}

export interface SubnetYield {
  netuid: number;
  name: string | null;
  subnet_apy_7d: number | null;
  subnet_apy_30d: number | null;
  yield_adjusted_score: number | null;
  validators: SubnetValidatorYield[];
}

export async function fetchSubnetYield(netuid: number): Promise<SubnetYield | null> {
  const r = await fetch(`${BASE}/subnets/${netuid}/yield`);
  if (!r.ok) return null;
  return r.json();
}

export interface DeregistrationInfo {
  rank: number | null;
  total_subnets: number | null;
  safety_pct: number | null;  // 100 = safest, 0 = most at risk
}

export interface SubnetMeta {
  registration_timestamp: string | null;
  active_validators: number | null;
  active_miners: number | null;
  active_keys: number | null;
  tempo: number | null;
  immunity_period: number | null;
  registration_cost_tao: number | null;
  description: string | null;
  category: string | null;
  github_url: string | null;
  website_url: string | null;
  discord_url: string | null;
  twitter_url: string | null;
}

export interface SubnetNote {
  id: number;
  netuid: number;
  content: string;
  created_at: string;
  updated_at: string;
}

export async function fetchNotes(netuid: number): Promise<SubnetNote[]> {
  const r = await fetch(`${BASE}/subnets/${netuid}/notes`);
  if (!r.ok) return [];
  return r.json();
}

export async function createNote(netuid: number, content: string): Promise<SubnetNote> {
  const r = await fetch(`${BASE}/subnets/${netuid}/notes`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ content }),
  });
  if (!r.ok) throw new Error("Failed to create note");
  return r.json();
}

export async function updateNote(netuid: number, noteId: number, content: string): Promise<SubnetNote> {
  const r = await fetch(`${BASE}/subnets/${netuid}/notes/${noteId}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ content }),
  });
  if (!r.ok) throw new Error("Failed to update note");
  return r.json();
}

export async function deleteNote(netuid: number, noteId: number): Promise<void> {
  const r = await fetch(`${BASE}/subnets/${netuid}/notes/${noteId}`, { method: "DELETE" });
  if (!r.ok) throw new Error("Failed to delete note");
}

export interface SubnetDetail {
  netuid: number;
  name: string | null;
  owner_hotkey: string | null;
  latest_score: {
    parabolic_score: number;
    flow_score: number;
    liquidity_score: number;
    quality_score: number;
    rank: number | null;
    scored_at: string;
    emission_yield_30d: number | null;
    flow_ema_30d: number | null;
    flow_ema_slope: number | null;
    vtrust_avg: number | null;
    vtrust_median: number | null;
    metagraph_validators: number | null;
    metagraph_miners: number | null;
  } | null;
  latest_pool: {
    block_number: number;
    tao_reserve: number | null;
    alpha_reserve: number | null;
    alpha_price_tao: number | null;
    slippage_1k_tao: number | null;
  } | null;
  deregistration: DeregistrationInfo | null;
  meta: SubnetMeta | null;
}

export interface ScorePoint {
  block_number: number;
  date: string;
  parabolic_score: number;
  flow_score: number;
  liquidity_score: number;
  quality_score: number;
}

export interface PricePoint {
  block_number: number;
  date: string;
  tao_reserve: number | null;
  alpha_price_tao: number | null;
}

export async function fetchLeaderboard(limit = 50): Promise<SubnetSummary[]> {
  const r = await fetch(`${BASE}/subnets?limit=${limit}`);
  const d = await r.json();
  return d.subnets;
}

export async function fetchSubnet(netuid: number): Promise<SubnetDetail> {
  const r = await fetch(`${BASE}/subnets/${netuid}`);
  return r.json();
}

export async function fetchScoreHistory(netuid: number, days = 365): Promise<ScorePoint[]> {
  const r = await fetch(`${BASE}/subnets/${netuid}/scores?days=${days}`);
  return r.json();
}

export async function fetchPoolHistory(netuid: number, days = 365): Promise<PricePoint[]> {
  const r = await fetch(`${BASE}/subnets/${netuid}/pool?days=${days}`);
  return r.json();
}

export interface ValidatorSummary {
  hotkey: string;
  name: string | null;
  alpha_rank: number | null;
  root_rank: number | null;
  active_subnets: number | null;
  dominance: number | null;
  global_alpha_stake_tao: number | null;
  composite_score: number | null;
  tier: number | null;
  scored_at: string | null;
  position_count: number;
  new_positions_7d: number;
  new_positions_24h: number;
  weighted_7d_return: number | null;
}

export interface ValidatorPosition {
  netuid: number;
  name: string | null;
  stake_tao: number | null;
  parabolic_score: number | null;
  price_change_7d: number | null;
  price_change_30d: number | null;
  alpha_price_tao: number | null;
  first_seen: string | null;
  is_new_7d: boolean;
  is_new_24h: boolean;
}

export async function fetchValidators(tier?: number): Promise<ValidatorSummary[]> {
  const url = tier ? `${BASE}/validators?limit=200&tier=${tier}` : `${BASE}/validators?limit=200`;
  const r = await fetch(url);
  const d = await r.json();
  return d.validators;
}

export async function fetchValidatorPositions(hotkey: string): Promise<ValidatorPosition[]> {
  const r = await fetch(`${BASE}/validators/${hotkey}/positions`);
  if (!r.ok) return [];
  return r.json();
}

export interface FlowPoint {
  date: string;
  block_number: number;
  daily_flow: number | null;   // TAO/day reserve delta
  flow_ema: number | null;     // 30-day half-life EMA
}

export async function fetchFlowHistory(netuid: number, days = 90): Promise<FlowPoint[]> {
  const r = await fetch(`${BASE}/subnets/${netuid}/flow?days=${days}`);
  if (!r.ok) return [];
  return r.json();
}

export interface RotationEvent {
  validator_hotkey: string;
  name: string | null;
  alpha_rank: number | null;
  direction: 'entering' | 'exiting';
  stake_tao: number | null;
  prev_stake_tao: number | null;
  delta_tao: number | null;
  delta_pct: number | null;
  epoch_block: number;
  detected_at: string;
}

export interface RotationSummary {
  netuid: number;
  name: string | null;
  entering: RotationEvent[];
  exiting: RotationEvent[];
  smart_money_exiting: number;
  exit_signal: boolean;
}

export async function fetchRotations(netuid: number, epochs = 5): Promise<RotationSummary | null> {
  const r = await fetch(`${BASE}/subnets/${netuid}/rotations?epochs=${epochs}`);
  if (!r.ok) return null;
  return r.json();
}

export async function fetchConsensus(netuid: number): Promise<ConsensusInfo | null> {
  const r = await fetch(`${BASE}/subnets/${netuid}/consensus`);
  if (!r.ok) return null;
  const d = await r.json();
  return d;
}

export interface TrailPoint {
  date: string;
  stop: number;
}

export interface BacktestTradeOut {
  id: number;
  strategy: string;
  entry_date: string;
  exit_date: string | null;
  entry_price: number;
  exit_price: number | null;
  size_tao: number;
  pnl: number | null;
  return_pct: number | null;
  status: string;
  trail_series: TrailPoint[];
}

export interface FloorPoint {
  date: string;
  floor: number;
}

export interface ChartResponse {
  netuid: number;
  name: string | null;
  price_series: PricePoint[];
  trades: BacktestTradeOut[];
  c1_floor_series: FloorPoint[];
}

export async function fetchSubnetChart(
  netuid: number,
  days = 415,
  strategy?: string,
): Promise<ChartResponse | null> {
  const params = new URLSearchParams({ days: String(days) });
  if (strategy) params.set("strategy", strategy);
  const r = await fetch(`${BASE}/subnets/${netuid}/chart?${params}`);
  if (!r.ok) return null;
  return r.json();
}

export async function fetchLeaderboardList(): Promise<{ netuid: number; name: string | null }[]> {
  const r = await fetch(`${BASE}/subnets?limit=200`);
  if (!r.ok) return [];
  const d = await r.json();
  return (d.subnets as SubnetSummary[]).map(s => ({ netuid: s.netuid, name: s.name }));
}

export interface BacktestSubnetPositionSummary {
  netuid: number;
  name: string | null;
  total_invested_tao: number;
  open_invested_tao: number;
  total_pnl_tao: number;
  roi_pct: number | null;
  trade_count: number;
  closed_count: number;
  win_count: number;
  win_rate_pct: number | null;
  avg_return_pct: number | null;
  strategies: string[];
}

export interface BacktestPositionProfit {
  id: number;
  netuid: number;
  name: string | null;
  strategy: string;
  entry_date: string;
  exit_date: string | null;
  size_tao: number;
  pnl_tao: number | null;
  return_pct: number | null;
  status: string;
}

export interface BacktestStrategySummary {
  strategy: string;
  trades: number;
  closed_trades: number;
  open_trades: number;
  total_invested_tao: number;
  total_pnl_tao: number;
  closed_pnl_tao: number;
  open_pnl_tao: number;
  roi_pct: number | null;
  win_rate_pct: number | null;
  median_return_pct: number | null;
  profit_factor: number | null;
  top1_share_pct: number | null;
  pnl_ex_top1_tao: number;
  pnl_ex_top5_tao: number;
  approved_core: boolean;
  gate_failures: string[];
}

export interface BacktestPortfolioResponse {
  scenario: string;
  cap_return: number | null;
  total_subnets: number;
  total_positions: number;
  total_invested_tao: number;
  open_invested_tao: number;
  total_pnl_tao: number;
  roi_pct: number | null;
  strategy_summaries: BacktestStrategySummary[];
  subnet_summaries: BacktestSubnetPositionSummary[];
  positions: BacktestPositionProfit[];
}

export async function fetchBacktestPortfolio(
  strategy?: string,
  scenario = "current",
  capReturn?: number | null,
  closedOnly = false,
): Promise<BacktestPortfolioResponse | null> {
  const params = new URLSearchParams();
  if (strategy && strategy !== "all") params.set("strategy", strategy);
  params.set("scenario", scenario);
  if (capReturn != null) params.set("cap_return", String(capReturn));
  if (closedOnly) params.set("closed_only", "true");
  const qs = params.toString();
  const r = await fetch(`${BASE}/backtest/portfolio${qs ? `?${qs}` : ""}`);
  if (!r.ok) return null;
  return r.json();
}

export interface ScannerDryRunStrategySummary {
  strategy: string;
  signals: number;
  already_open: number;
  would_insert: number;
  blocked_by_risk: number;
  required_tao: number;
}

export interface ScannerDryRunCandidate {
  netuid: number;
  name: string | null;
  strategy: string;
  scanner_label: string;
  entry_price: number;
  size_tao: number;
  already_open: boolean;
  would_insert: boolean;
  risk_status: string;
  risk_reason: string | null;
  approval_required: boolean;
  open_trade_id: number | null;
  open_entry_date: string | null;
  open_pnl_tao: number | null;
  pchg7: number | null;
  rchg7: number | null;
  range30: number | null;
  price_pct_of_ath: number | null;
  parabolic_score: number | null;
  flow_score: number | null;
  score_slope: number | null;
  days_active: number | null;
}

export interface ScannerDryRunResponse {
  total_signal_rows: number;
  already_open_rows: number;
  would_insert_rows: number;
  blocked_by_risk_rows: number;
  required_tao: number;
  open_tao: number;
  risk_passed: boolean;
  risk_messages: string[];
  limits: {
    max_new_tao: number;
    max_total_open_tao: number;
    max_new_positions: number;
  };
  by_strategy: ScannerDryRunStrategySummary[];
  candidates: ScannerDryRunCandidate[];
}

export async function fetchScannerDryRun(): Promise<ScannerDryRunResponse | null> {
  const r = await fetch(`${BASE}/scanner/dry-run`);
  if (!r.ok) return null;
  return r.json();
}

export interface ExecutionLedgerEntry {
  id: number;
  trade_id: number | null;
  strategy: string;
  netuid: number;
  action: string;
  status: string;
  requested_size_tao: number | null;
  requested_price: number | null;
  filled_size_tao: number | null;
  filled_price: number | null;
  operator: string | null;
  approval_note: string | null;
  tx_hash: string | null;
  error_message: string | null;
  event_payload: Record<string, unknown> | null;
  created_at: string;
  updated_at: string;
}

export interface ExecutionLedgerSummary {
  wallet_execution_enabled: boolean;
  total_events: number;
  by_status: Record<string, number>;
  by_action: Record<string, number>;
  pending_reconciliation: number;
  orphaned_trade_refs: number;
  real_fill_events: number;
  warnings: string[];
}

export interface ExecutionLedgerResponse {
  summary: ExecutionLedgerSummary;
  entries: ExecutionLedgerEntry[];
}

export async function fetchExecutionLedger(limit = 100): Promise<ExecutionLedgerResponse | null> {
  const r = await fetch(`${BASE}/execution/ledger?limit=${limit}`);
  if (!r.ok) return null;
  return r.json();
}

export interface ParityStatusResponse {
  passed: boolean;
  days_checked: number;
  expected_signals: number;
  matched_signals: number;
  missing_signals: number;
  extra_signals: number;
  failed_days: number;
}

export interface ExecutionActionResponse {
  id: number;
  status: string;
  trade_id: number | null;
  message: string;
}

export interface ExecutionProposalResponse {
  created: number;
  skipped: number;
  message: string;
}

export async function fetchParityStatus(limit = 10, chronological = true): Promise<ParityStatusResponse | null> {
  const r = await fetch(`${BASE}/execution/parity?limit=${limit}&chronological=${chronological ? "true" : "false"}`);
  if (!r.ok) return null;
  return r.json();
}

export async function seedExecutionProposals(operator: string, note?: string): Promise<ExecutionProposalResponse> {
  const r = await fetch(`${BASE}/execution/proposals`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ operator, note }),
  });
  if (!r.ok) throw new Error(await r.text());
  return r.json();
}

export async function approveExecutionProposal(id: number, operator: string, note?: string): Promise<ExecutionActionResponse> {
  const r = await fetch(`${BASE}/execution/ledger/${id}/approve`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ operator, note }),
  });
  if (!r.ok) throw new Error(await r.text());
  return r.json();
}

export async function rejectExecutionProposal(id: number, operator: string, note?: string): Promise<ExecutionActionResponse> {
  const r = await fetch(`${BASE}/execution/ledger/${id}/reject`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ operator, note }),
  });
  if (!r.ok) throw new Error(await r.text());
  return r.json();
}

export interface FundStrategyProfile {
  code: string;
  display_name: string;
  short_name: string;
  thesis: string;
  trigger: string;
  invalidation: string;
  exit_rule: string;
  regime_fit: string;
  typical_holding_time: string;
}

export interface FundPosition {
  id: number;
  netuid: number;
  name: string | null;
  strategy: FundStrategyProfile;
  source: string;
  entry_date: string;
  held_days: number;
  entry_price: number;
  current_price: number | null;
  size_tao: number;
  current_value_tao: number;
  realized_pnl_tao: number;
  unrealized_pnl_tao: number;
  price_pnl_tao: number;
  staking_carry_tao: number;
  total_pnl_tao: number;
  return_pct: number | null;
  partial_take_profit: boolean;
  partial_take_profit_date: string | null;
  exit_rule: string;
  invalidation: string;
  staking_status: string;
  staking_validator: string | null;
  stake_date: string | null;
  unstake_date: string | null;
  staking_apy_30d_pct: number | null;
  staking_recommendation: string;
  yield_earned_tao: number;
  staking_rewards_tao: number;
  fees_tao: number;
  notes: string | null;
  next_action: string;
  risk: {
    tao_reserve: number | null;
    slippage_1k_tao: number | null;
    parabolic_score: number | null;
    flow_score: number | null;
  };
}

export interface StrategyScorecard {
  strategy: FundStrategyProfile;
  trades: number;
  closed_trades: number;
  open_trades: number;
  total_pnl_tao: number;
  closed_pnl_tao: number;
  open_pnl_tao: number;
  roi_pct: number | null;
  win_rate_pct: number | null;
  median_return_pct: number | null;
  avg_return_pct: number | null;
  average_loss_tao: number | null;
  profit_factor: number | null;
  top_winner_dependence_pct: number | null;
  pnl_ex_top_winner_tao: number;
  pnl_ex_top5_tao: number;
  would_lose_without_top_winner: boolean;
  approved_core: boolean;
  gate_failures: string[];
  typical_holding_time: string;
  current_regime_fit: string;
}

export interface FundSignal {
  netuid: number;
  name: string | null;
  strategy: FundStrategyProfile;
  action_bucket: string;
  position_size_tao: number;
  expected_risk_tao: number;
  entry_price: number;
  risk_status: string;
  risk_reason: string | null;
  approval_required: boolean;
  thesis: string;
  trigger: string;
  invalidation: string;
  staking_yield_impact: {
    apy_30d_pct: number | null;
    recommendation: string;
  };
  historical_strategy_quality: StrategyScorecard | null;
  features: Record<string, number | null>;
}

export interface FundSignalQueue {
  summary: {
    total: number;
    new_buy: number;
    already_owned: number;
    risk_blocked: number;
    required_tao: number;
    risk_passed: boolean;
  };
  buckets: Record<"New Buy" | "Already Owned" | "Exit Watch" | "Blocked by Risk" | "Needs Review", FundSignal[]>;
}

export interface RiskSummary {
  gross_exposure_tao: number;
  available_new_tao: number;
  available_total_open_tao: number;
  limits: {
    max_new_tao: number;
    max_total_open_tao: number;
    max_new_positions: number;
    max_per_subnet_exposure_tao: number;
    max_strategy_exposure_tao: number;
  };
  concentration_pct: number;
  largest_winner_dependence_pct: number | null;
  would_lose_without_top_trade: boolean;
  pnl_ex_top_trade_tao: number;
  largest_winner: FundPosition | null;
  largest_loser: FundPosition | null;
  drawdown_tao: number;
  blocked_signals: FundSignal[];
  liquidity_warnings: Array<{
    netuid: number;
    name: string | null;
    message: string;
    tao_reserve: number | null;
    slippage_1k_tao: number | null;
  }>;
}

export interface FundCockpitResponse {
  summary: {
    capital_deployed_tao: number;
    open_pnl_tao: number;
    realized_pnl_tao: number;
    staking_carry_tao: number;
    open_positions: number;
    signals_needing_review: number;
    new_buy_signals: number;
    risk_blocked_signals: number;
    wallet_execution_enabled: boolean;
  };
  risk: RiskSummary;
  action_queue: FundSignalQueue;
  top_attribution: {
    winners: FundPosition[];
    losers: FundPosition[];
    strategy_scorecards: StrategyScorecard[];
  };
}

export interface PositionsCurrentResponse {
  total: number;
  positions: FundPosition[];
}

export interface StakingCarryResponse {
  summary: {
    open_positions: number;
    estimated_carry_tao: number;
    realized_carry_tao: number;
    tracking_mode: string;
    by_recommendation: Record<string, number>;
  };
  positions: FundPosition[];
}

export interface StrategyLabResponse {
  scorecards: StrategyScorecard[];
  robustness_focus: Record<string, unknown>;
  tao_benchmark: Record<string, unknown>;
}

export interface TaoOverlayResponse {
  mode: string;
  live_futures_execution: boolean;
  wallet_execution_enabled: boolean;
  benchmark: Record<string, string>;
  research_tracks: string[];
  risk_controls_required: string[];
}

export async function fetchFundCockpit(): Promise<FundCockpitResponse | null> {
  const r = await fetch(`${BASE}/fund/cockpit`);
  if (!r.ok) return null;
  return r.json();
}

export async function fetchCurrentPositions(): Promise<PositionsCurrentResponse | null> {
  const r = await fetch(`${BASE}/positions/current`);
  if (!r.ok) return null;
  return r.json();
}

export async function fetchSignalQueue(): Promise<FundSignalQueue | null> {
  const r = await fetch(`${BASE}/signals/queue`);
  if (!r.ok) return null;
  return r.json();
}

export async function fetchRiskSummary(): Promise<RiskSummary | null> {
  const r = await fetch(`${BASE}/risk/summary`);
  if (!r.ok) return null;
  return r.json();
}

export async function fetchStakingCarry(): Promise<StakingCarryResponse | null> {
  const r = await fetch(`${BASE}/staking/carry`);
  if (!r.ok) return null;
  return r.json();
}

export async function fetchStrategyLab(): Promise<StrategyLabResponse | null> {
  const r = await fetch(`${BASE}/research/strategy-lab`);
  if (!r.ok) return null;
  return r.json();
}

export async function fetchTaoOverlay(): Promise<TaoOverlayResponse | null> {
  const r = await fetch(`${BASE}/tao/overlay`);
  if (!r.ok) return null;
  return r.json();
}

export interface ManualTradeCreate {
  netuid: number;
  strategy: string;
  source: string;
  entry_date: string;
  entry_price: number;
  size_tao: number;
  alpha_qty: number;
  notes?: string;
}

export interface ManualTradeUpdate {
  action: "partial_sell" | "exit";
  event_date: string;
  price?: number;
  alpha_qty?: number;
  tao_amount?: number;
  fees_tao?: number;
  reason?: string;
  notes?: string;
}

export interface ManualStakingUpdate {
  is_staked: boolean;
  validator_hotkey?: string;
  stake_date?: string;
  unstake_date?: string;
  rewards_tao?: number;
  notes?: string;
}

export async function createManualTrade(body: ManualTradeCreate): Promise<{ id: number; status: string; message: string }> {
  const r = await fetch(`${BASE}/positions/manual`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!r.ok) throw new Error(await r.text());
  return r.json();
}

export async function updateManualTrade(id: number, body: ManualTradeUpdate): Promise<{ id: number; status: string; message: string }> {
  const r = await fetch(`${BASE}/positions/manual/${id}/update`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!r.ok) throw new Error(await r.text());
  return r.json();
}

export async function updateManualStaking(id: number, body: ManualStakingUpdate): Promise<{ id: number; status: string; message: string }> {
  const r = await fetch(`${BASE}/positions/manual/${id}/staking`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!r.ok) throw new Error(await r.text());
  return r.json();
}
