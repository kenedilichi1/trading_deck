import type { RiskChanges, SettingField } from "@/api/types";
import { readNumericField } from "@/lib/riskMath";
import { readChoice, readPairs } from "./helpers";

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

export const EMPTY_DRAFT: AdvancedDraft = {
  pairs: null,
  openTrades: null,
  currencyPct: null,
  newsImpact: null,
  newsBefore: null,
  newsAfter: null,
  leverageOn: null,
  leverageCap: null,
  shockMult: null,
};

export function readCurrent(fields: SettingField[]): CurrentLimits {
  return {
    pairs: readPairs(fields),
    openTrades: readNumericField(fields, "exposure.max_open_trades") ?? 3,
    currencyPct:
      readNumericField(fields, "exposure.max_risk_per_currency_pct") ?? 1.5,
    newsImpact: readChoice(fields, "news_blackout.impact", "medium"),
    newsBefore: readNumericField(fields, "news_blackout.minutes_before") ?? 30,
    newsAfter: readNumericField(fields, "news_blackout.minutes_after") ?? 30,
    leverage: readNumericField(fields, "leverage.max_leverage"),
    shockMult:
      readNumericField(fields, "shock.elevated_size_multiplier") ?? 0.5,
  };
}

/** The values the controls show: the draft where touched, today's value otherwise. */
export function draftValues(current: CurrentLimits, draft: AdvancedDraft) {
  return {
    pairs: draft.pairs ?? current.pairs,
    openTrades: draft.openTrades ?? current.openTrades,
    currencyPct: draft.currencyPct ?? current.currencyPct,
    newsImpact: draft.newsImpact ?? current.newsImpact,
    newsBefore: draft.newsBefore ?? current.newsBefore,
    newsAfter: draft.newsAfter ?? current.newsAfter,
    leverageOn: draft.leverageOn ?? current.leverage !== null,
    leverageCap: draft.leverageCap ?? current.leverage ?? 30,
    shockMult: draft.shockMult ?? current.shockMult,
  };
}

const sameSet = (a: string[], b: string[]) =>
  [...a].sort().join() === [...b].sort().join();

function changed<T>(draftValue: T | null, now: T): draftValue is T {
  return draftValue !== null && draftValue !== now;
}

/** Only what differs from today, in the form the API expects. */
export function draftChanges(
  current: CurrentLimits,
  draft: AdvancedDraft,
): RiskChanges {
  const values = draftValues(current, draft);
  const out: RiskChanges = {};
  if (draft.pairs !== null && !sameSet(draft.pairs, current.pairs))
    out["allowed_pairs"] = draft.pairs;
  if (changed(draft.openTrades, current.openTrades))
    out["exposure.max_open_trades"] = draft.openTrades;
  if (changed(draft.currencyPct, current.currencyPct)) {
    out["exposure.max_risk_per_currency_pct"] = String(draft.currencyPct);
  }
  if (changed(draft.newsImpact, current.newsImpact))
    out["news_blackout.impact"] = draft.newsImpact;
  if (changed(draft.newsBefore, current.newsBefore))
    out["news_blackout.minutes_before"] = draft.newsBefore;
  if (changed(draft.newsAfter, current.newsAfter))
    out["news_blackout.minutes_after"] = draft.newsAfter;
  if (draft.leverageOn !== null || draft.leverageCap !== null) {
    const next = values.leverageOn ? values.leverageCap : null;
    if (next !== current.leverage) out["leverage.max_leverage"] = next;
  }
  if (changed(draft.shockMult, current.shockMult)) {
    out["shock.elevated_size_multiplier"] = String(draft.shockMult);
  }
  return out;
}
