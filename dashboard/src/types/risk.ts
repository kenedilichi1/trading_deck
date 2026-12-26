

export interface RiskPreset {
  id: "very_careful" | "careful" | "standard";
  name: string;
  tagline: string;
  /** Percentages of account balance (also the exact dollar values at $100). */
  perTradePct: number;
  dailyPct: number;
  weeklyPct: number;
  maxDrawdownPct: number;
  maxRiskPct: number;
}

export interface StopRow {
  pips: number;
  lossDollars: number;
  sharePct: number;
  allowed: boolean;
}

export interface RealityCheck {
  balance: number;
  riskPct: number;
  maxLossDollars: number;
  minTradeRiskRange: [number, number];
  rows: StopRow[];
  /** True when even the tightest typical 10-pip stop exceeds the dollar limit. */
  refusesAlmostAll: boolean;
  /** True when 10-pip fits but 20-30 pip stops may be skipped. */
  tight: boolean;
  summary: string;
}

export type TradeabilityStatus = "ready" | "tight" | "blocked" | "trading_off";

export interface TradeabilityResult {
  status: TradeabilityStatus;
  label: string;
  explanation: string;
}
