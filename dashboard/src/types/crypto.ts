import type { components } from "@/api/schema";
import type { KillSwitchState } from "@/types/api";

export type MarketScope = "all" | "forex" | "crypto";
export type CryptoMode = "paper" | "testnet" | "live";
export type MarketKind = "fx" | "crypto_spot" | "crypto_perp";
export type CryptoFetchTimeframe = "M15" | "H1" | "H4" | "D1";

export interface CryptoInstrumentView {
  symbol: string;
  base: string;
  quote: string;
  market_kind: MarketKind;
  min_qty: string;
  qty_step: string;
  funding_interval_hours: number | null;
  latest_funding_rate_pct: number | null;
  latest_annualized_pct: number | null;
  latest_funding_time: string | null;
  funding_count: number;
}

export interface CryptoStrategyView {
  ok: boolean;
  errors: string[];
  name: string;
  pairs: string[];
  timeframe: string | null;
  direction: string | null;
  tunable_count: number;
  source: string;
  path: string;
}

export interface CryptoPolicySummary {
  account_mode: CryptoMode;
  allowed_pairs: string[];
  risk_pct: number;
  max_risk_pct: number;
  default_leverage: number;
  max_leverage: number;
  daily_loss_pct: number;
  weekly_loss_pct: number;
  max_drawdown_pct: number;
  max_open_positions: number;
  max_group_risk_pct: number;
}

export interface CryptoStatusResponse {
  mode: CryptoMode;
  policy?: CryptoPolicySummary | null;
  policy_error?: string | null;
  kill_switch: KillSwitchState;
  forex_kill_switch?: KillSwitchState;
  global_kill_switch: KillSwitchState;
  effective_killed: boolean;
  instruments: CryptoInstrumentView[];
  strategies: CryptoStrategyView[];
}

export interface CryptoPreflightCheck {
  name: string;
  ok: boolean;
  detail: string;
}

export interface CryptoPreflightResponse {
  ok: boolean;
  configured: boolean;
  account_mode: string;
  has_contract_trade: boolean;
  has_spot_trade: boolean;
  has_withdrawal_permission: boolean;
  checks: CryptoPreflightCheck[];
  error: string | null;
}

export interface CryptoFundingItem {
  funding_time: string;
  rate: string;
  rate_pct: number;
  annualized_pct: number;
}

export interface CryptoFundingResponse {
  symbol: string;
  count: number;
  latest_rate_pct: number | null;
  latest_annualized_pct: number | null;
  avg_annualized_pct: number | null;
  items: CryptoFundingItem[];
}

export interface CryptoFetchParams {
  symbol: string;
  timeframe?: CryptoFetchTimeframe;
  days?: number;
  include_spot?: boolean;
}

export interface CryptoBacktestParams {
  spec: string;
  symbol: string;
  start_equity?: number;
  risk_pct?: number;
  max_leverage?: number;
}

export interface CryptoBacktestJobResult {
  kind: "crypto_backtest";
  strategy: string;
  symbol: string;
  timeframe: string;
  bars_count: number;
  funding_count: number;
  trades: number;
  net_pnl: number;
  return_pct: number;
  cagr_pct: number;
  max_drawdown_pct: number;
  sharpe: number;
  calmar: number | null;
  win_rate_pct: number;
  total_fees: number;
  total_funding_pnl: number;
  benchmark_return_pct: number;
  benchmark_sharpe: number;
  benchmark_max_drawdown_pct: number;
  beats_benchmark: boolean;
}

export type CryptoFundingCaptureSymbol = "BTCUSDT" | "ETHUSDT";
export type CryptoFundingCaptureTimeframe = "H1" | "H4";

export interface CryptoFundingCaptureParams {
  perp_symbol: CryptoFundingCaptureSymbol;
  timeframe: CryptoFundingCaptureTimeframe;
  start_equity?: number;
  allocation_pct?: number;
  entry_annualized_pct?: number;
  exit_annualized_pct?: number;
}

export interface CryptoFundingCaptureJobResult {
  kind: "crypto_funding_capture";
  perp_symbol: string;
  spot_symbol: string;
  timeframe: string;
  trades: number;
  net_pnl: number;
  return_pct: number;
  cagr_pct: number;
  max_drawdown_pct: number;
  sharpe: number;
  calmar: number | null;
  total_fees: number;
  total_funding_pnl: number;
  benchmark_return_pct: number;
  benchmark_sharpe: number;
  benchmark_max_drawdown_pct: number;
  beats_benchmark: boolean;
}

export type CryptoBarsSource =
  components["schemas"]["CryptoBarsResponse"]["source"];

export type CryptoBarsResponse = components["schemas"]["CryptoBarsResponse"];

export type CryptoJournalOutcome =
  | "filled"
  | "dry_run"
  | "rejected"
  | "emergency_closed";

export interface CryptoJournalItem {
  time: string;
  strategy: string;
  symbol: string;
  side: string;
  client_order_id: string;
  outcome: CryptoJournalOutcome;
  qty: string;
  entry_price: string;
  stop_loss: string;
  bull_case: string;
  bear_case: string;
  reasons: string[];
  kill_switch_triggered: boolean;
}

export interface CryptoJournalResponse {
  count: number;
  items: CryptoJournalItem[];
}

export type CryptoAccountResponse =
  components["schemas"]["CryptoAccountResponse"];

export type CryptoOpenPositionView =
  components["schemas"]["CryptoOpenPositionView"];

export type CryptoRunStepParams = components["schemas"]["CryptoRunStepParams"];

export type CryptoRunStepResult = components["schemas"]["CryptoRunStepResult"];

type SchemaCryptoValidateParams = components["schemas"]["CryptoValidateParams"];

export type CryptoValidateParams = Pick<SchemaCryptoValidateParams, "spec"> &
  Partial<Omit<SchemaCryptoValidateParams, "spec">>;

export type CryptoValidateJobResult =
  components["schemas"]["CryptoValidateJobResult"];

export type CryptoWalkForwardFold =
  components["schemas"]["CryptoWalkForwardFold"];

export type CryptoStressScenarioResult =
  components["schemas"]["CryptoStressScenarioResult"];

export type CryptoClosePositionResponse =
  components["schemas"]["CryptoClosePositionResponse"];

export type CryptoFlattenResponse =
  components["schemas"]["CryptoFlattenResponse"];
