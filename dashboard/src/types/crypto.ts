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

export type CryptoPolicySummary =
  components["schemas"]["CryptoPolicySummary"];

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

export type CryptoFundingCaptureSymbol =
  components["schemas"]["CryptoFundingCaptureParams"]["perp_symbol"];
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

export type CryptoSpotRulesResponse =
  components["schemas"]["CryptoSpotRulesResponse"];

export type CryptoSpotRuleItem =
  components["schemas"]["CryptoSpotPairRuleView"];

export type CryptoEffectiveLimitsView =
  components["schemas"]["CryptoEffectiveLimitsView"];

export type CryptoPaperPositionView =
  components["schemas"]["CryptoPaperPositionView"];

export type CryptoPaperClosedTradeView =
  components["schemas"]["CryptoPaperClosedTradeView"];

export type CryptoPaperResponse =
  components["schemas"]["CryptoPaperResponse"];

export type CryptoPaperResetRequest =
  components["schemas"]["CryptoPaperResetRequest"];

export type CryptoDepositItemView =
  components["schemas"]["CryptoDepositItemView"];

export type CryptoReturnSummaryView =
  components["schemas"]["CryptoReturnSummaryView"];

export type CryptoDepositsResponse =
  components["schemas"]["CryptoDepositsResponse"];

export type CryptoDepositCreateRequest =
  components["schemas"]["CryptoDepositCreateRequest"];

export type CryptoDepositCreateResponse =
  components["schemas"]["CryptoDepositCreateResponse"];

export type CryptoSymbol = CryptoRunStepParams["symbol"];

export type CryptoMarketMapResponse =
  components["schemas"]["CryptoMarketMapResponse"];

export type CryptoMarketMapTimeframe = CryptoMarketMapResponse["timeframe"];

export type CryptoZoneView = components["schemas"]["CryptoZoneView"];

export type CryptoStructureBreakView =
  components["schemas"]["CryptoStructureBreakView"];

export type CryptoSwingView = components["schemas"]["CryptoSwingView"];

export type CryptoVolumeView = components["schemas"]["CryptoVolumeView"];

export type CryptoPositioningView =
  components["schemas"]["CryptoPositioningView"];

export type CryptoMomentumView = components["schemas"]["CryptoMomentumView"];

export type CryptoMtfView = components["schemas"]["CryptoMtfView"];

export type AblationItem = components["schemas"]["AblationItem"];

export type RandomEntryBenchmarkResult =
  components["schemas"]["RandomEntryBenchmarkResult"];

export interface CryptoMarketMapQuery {
  symbol?: string;
  timeframe?: CryptoMarketMapTimeframe;
  source?: CryptoBarsSource;
  limit?: number;
  includeMtf?: boolean;
}

export type CryptoAutopilotStatus =
  components["schemas"]["CryptoAutopilotStatusResponse"];
export type CryptoAutopilotDesks =
  components["schemas"]["CryptoAutopilotDesksResponse"];
export type CryptoAutopilotCatalogue =
  components["schemas"]["CryptoAutopilotCatalogueResponse"];
export type CryptoAutopilotCatalogueStrategy =
  components["schemas"]["CatalogueStrategy"];
export type AutopilotDesk = components["schemas"]["AutopilotConfig"]["desk"];
export type AutopilotLaneStatus = components["schemas"]["AutopilotLaneStatus"];
export type AutopilotState = CryptoAutopilotStatus["state"];

export type CryptoScorecardResponse = components["schemas"]["ScorecardResponse"];
export type CryptoScorecardRow = components["schemas"]["ScorecardRowView"];
export type CryptoLedgerResponse = components["schemas"]["LedgerResponse"];
export type CryptoLedgerTrade = components["schemas"]["LedgerTradeView"];
export type ScorecardDesk = AutopilotDesk | "all";

export type CryptoShadowSummary = components["schemas"]["ShadowSummaryResponse"];
export type CryptoShadowReasonRow = components["schemas"]["ShadowReasonRowView"];
export type CryptoShadowStrategyRow = components["schemas"]["ShadowStrategyRowView"];
export type CryptoShadowResponse = components["schemas"]["ShadowResponse"];
export type CryptoShadowSignal = components["schemas"]["ShadowSignalView"];

export type CryptoStrategyPauses = components["schemas"]["StrategyPausesResponse"];
export type CryptoStrategyPauseRow = components["schemas"]["StrategyPauseRow"];
export type CryptoResumedStrategy = components["schemas"]["ResumedStrategy"];
