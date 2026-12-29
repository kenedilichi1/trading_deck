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

export interface CryptoStatusResponse {
  mode: CryptoMode;
  kill_switch: KillSwitchState;
  forex_kill_switch?: KillSwitchState;
  global_kill_switch: KillSwitchState;
  effective_killed: boolean;
  instruments: CryptoInstrumentView[];
  strategies: CryptoStrategyView[];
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
}
