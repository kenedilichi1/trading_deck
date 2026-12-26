import type { Outcome } from "@/types/api";

export interface DecisionFilters {
  outcome?: Outcome | "";
  strategy?: string;
  since?: string;
  before?: string;
  limit?: number;
}

export interface BarsQuery {
  symbol: string;
  timeframe: string;
  start?: string;
  end?: string;
}

export interface NewsFilters {
  currency?: string;
  severity?: string;
  limit?: number;
}

export interface CalendarFilters {
  currency?: string;
  days_ahead?: number;
  days_back?: number;
}
