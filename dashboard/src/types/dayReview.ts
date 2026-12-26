

export interface DayReviewSignal {
  time: string;
  side: "buy" | "sell";
  entry_price: string;
  stop_price: string | null;
  status: "permitted" | "blocked";
  blocked_by: string | null;
}

export interface DayStrategyReview {
  name: string;
  group: "baseline" | "inbox";
  timeframe: string;
  source: string;
  status: "ok" | "no_data" | "error";
  signals: DayReviewSignal[];
  permitted_buy: number;
  permitted_sell: number;
  note: string;
}

export interface DayReviewConsensus {
  aligned_buy: number;
  aligned_sell: number;
  conflict: boolean;
  note: string;
}

export interface DayReviewResponse {
  symbol: string;
  review_date: string | null;
  available_pairs: string[];
  consensus: DayReviewConsensus;
  strategies: DayStrategyReview[];
  warnings: string[];
}
