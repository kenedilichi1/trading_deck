

/** What the settings say today. */
export interface CurrentLimits {
  pairs: string[];
  openTrades: number;
  currencyPct: number;
  newsImpact: string;
  newsBefore: number;
  newsAfter: number;
  /** null means trading is turned off. */
  leverage: number | null;
  shockMult: number;
}

/** What the owner has touched in the Advanced section. null means "not touched". */
export interface AdvancedDraft {
  pairs: string[] | null;
  openTrades: number | null;
  currencyPct: number | null;
  newsImpact: string | null;
  newsBefore: number | null;
  newsAfter: number | null;
  leverageOn: boolean | null;
  leverageCap: number | null;
  shockMult: number | null;
}
