import type { components } from "@/api/schema";



export interface ResearchStrategyOption {
  name: string;
  group: "baseline" | "inbox";
  timeframe: string;
}

export interface StressScenarioResult {
  name: string;
  label: string;
  slippage_pips: number;
  commission_per_lot: number;
  trades: number;
  win_rate_pct: number;
  net_return_pct: number;
  expectancy_r: number;
  max_drawdown_pct: number;
  profit_factor: number | null;
  survives: boolean;
}

export interface MonteCarloSummary {
  iterations: number;
  trades: number;
  median_max_drawdown_pct: number;
  p95_max_drawdown_pct: number;
  worst_max_drawdown_pct: number;
}

export interface RegimeBucketStats {
  dimension: "trend" | "volatility" | "session";
  bucket: string;
  label: string;
  trades: number;
  win_rate_pct: number;
  net_pnl: number;
  average_r: number;
  profit_factor: number | null;
}

export interface ResearchStressResponse {
  symbol: string;
  strategy: string;
  timeframe: string | null;
  bars_used: number;
  scenarios: StressScenarioResult[];
  monte_carlo: MonteCarloSummary | null;
  regimes?: RegimeBucketStats[];
  available_pairs: string[];
  available_strategies: ResearchStrategyOption[];
  warnings: string[];
}

export type FamilyHonesty = components["schemas"]["FamilyHonesty"];
export type ResearchHonestyResponse = components["schemas"]["ResearchHonestyResponse"];
