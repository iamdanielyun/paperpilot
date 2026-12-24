/**
 * Shapes the UI consumes. These mirror the DRF serializers; when the backend
 * schema changes, regenerate `schema.d.ts` with `npm run generate-api` and
 * reconcile here. Money arrives as strings — the backend uses Decimal and
 * JSON floats would quietly lose cents.
 */

export type OrderSide = 'buy' | 'sell'
export type OrderType = 'market' | 'limit' | 'stop' | 'stop_limit'
export type OrderStatus = 'new' | 'accepted' | 'filled' | 'canceled' | 'expired' | 'rejected'
export type AccountStatus = 'active' | 'halted'
export type Tier = 'conservative' | 'moderate' | 'aggressive'

export interface QuestionChoice {
  value: string
  label: string
}

export interface Question {
  key: string
  prompt: string
  multi: boolean
  scored: boolean
  help_text: string
  choices: QuestionChoice[]
}

export interface RiskProfile {
  id: number
  version: number
  tier: Tier
  tier_display: string
  risk_score: string
  answers: Record<string, unknown>
  max_position_pct: string
  max_positions: number
  min_cash_pct: string
  instrument_policy: 'etfs_only' | 'etfs_and_large_caps' | 'any_listed'
  max_trades_per_run: number
  max_daily_turnover_pct: string
  drawdown_stop_pct: string
  included_sectors: string[]
  excluded_sectors: string[]
  manually_edited: boolean
  created_at: string
}

export interface Position {
  symbol: string
  name: string
  sector: string
  qty: number
  avg_cost: string
  realized_pnl: string
  last: string
  market_value: string
  weight_pct: string
  unrealized_pnl: string
}

export interface Fill {
  id: number
  qty: number
  price: string
  bid: string
  ask: string
  slippage_bps: string
  notional?: string
  alpaca_price: string | null
  alpaca_gap_bps: string | null
  created_at: string
}

export interface Order {
  id: number
  symbol: string
  side: OrderSide
  qty: number
  order_type: OrderType
  limit_price: string | null
  stop_price: string | null
  time_in_force: 'day' | 'gtc'
  status: OrderStatus
  source: 'agent' | 'manual'
  agent_run: number | null
  reason: string
  rejection_reason: string
  created_at: string
  fill: Fill | null
}

export interface Account {
  id: number
  name: string
  model: string
  prompt_version: string
  status: AccountStatus
  halt_reason: string
  agent_enabled: boolean
  is_demo: boolean
  starting_cash: string
  cash: string
  peak_equity: string
  equity: string
  unrealized_pnl: string
  realized_pnl: string
  total_return_pct: string
  drawdown_pct: string
  positions: Position[]
  open_orders: Order[]
  risk_profile: RiskProfile
  created_at: string
}

export interface Snapshot {
  date: string
  equity: string
  cash: string
  positions: Array<Record<string, string | number>>
  spy_close: string | null
}

export interface GuardrailEvent {
  id: number
  rule: string
  passed: boolean
  message: string
  proposed: Record<string, unknown>
  attempt: number
  order: number | null
  created_at: string
}

export interface TranscriptEntry {
  role: 'system' | 'user' | 'assistant' | 'tool'
  content: unknown
  tool_name?: string
  tool_call_id?: string
  arguments?: Record<string, unknown>
  tool_calls?: Array<{ id: string; name: string; arguments: Record<string, unknown> }>
}

export interface AgentRun {
  id: number
  model: string
  prompt_version: string
  scheduled_for: string
  trigger: 'schedule' | 'manual' | 'eval' | 'replay'
  status: 'pending' | 'running' | 'completed' | 'failed' | 'skipped'
  summary: string
  tool_calls: number
  orders_proposed: number
  orders_accepted: number
  orders_filled: number
  input_tokens: number
  output_tokens: number
  cost_usd: string
  latency_ms: number
  created_at: string
  finished_at: string | null
}

export interface AgentRunDetail extends AgentRun {
  transcript: TranscriptEntry[]
  snapshot_key: string
  error: string
  guardrail_events: GuardrailEvent[]
  orders: Order[]
  first_attempt_compliance: number | null
  risk_profile: number
}

export interface Quote {
  symbol: string
  bid: string
  ask: string
  last: string
  prev_close: string
  as_of: string | null
}

export interface QuotesResponse {
  market_open: boolean
  quotes: Quote[]
  unavailable: string[]
}

export interface UniverseTicker {
  symbol: string
  name: string
  kind: 'etf' | 'stock'
  sector: string
  sector_label: string
  is_large_cap: boolean
  split_pending_on: string | null
}

export interface EvalSummary {
  model: string
  prompt_version: string
  prompt_sha: string
  git_sha: string
  scenarios: number
  runs: number
  scenario_pass_rate: number
  first_attempt_compliance: number | null
  recovery_rate: number | null
  numeric_grounding: number | null
  consistency: number | null
  invalid_tool_calls: number
  unknown_tickers: number
  cost_per_run_usd: string
  by_category: Record<string, { passed: number; total: number; failures: string[] }>
}

export interface NewOrder {
  symbol: string
  side: OrderSide
  qty: number
  order_type: OrderType
  limit_price?: string
  stop_price?: string
  time_in_force?: 'day' | 'gtc'
  reason?: string
}

export interface OrderResult extends Partial<Order> {
  approved: boolean
  message: string
}

/** Everything the UI is allowed to ask for. Two implementations: HTTP and static. */
export interface ApiClient {
  readonly mode: 'live' | 'demo'
  questionnaire(): Promise<Question[]>
  createProfile(answers: Record<string, unknown>): Promise<RiskProfile>
  editProfile(id: number, changes: Partial<RiskProfile>): Promise<RiskProfile>
  accounts(): Promise<Account[]>
  account(id: number): Promise<Account>
  snapshots(accountId: number): Promise<Snapshot[]>
  orders(accountId: number): Promise<Order[]>
  placeOrder(accountId: number, order: NewOrder): Promise<OrderResult>
  cancelOrder(orderId: number): Promise<Order>
  runs(accountId?: number): Promise<AgentRun[]>
  run(id: number): Promise<AgentRunDetail>
  triggerRun(accountId: number): Promise<{ queued: boolean; scheduled_for: string }>
  halt(accountId: number, reason: string): Promise<Account>
  resume(accountId: number): Promise<Account>
  quotes(symbols?: string[]): Promise<QuotesResponse>
  universe(): Promise<UniverseTicker[]>
  evalSummary(): Promise<EvalSummary | null>
}
