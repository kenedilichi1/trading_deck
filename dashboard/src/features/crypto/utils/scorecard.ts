/** Plain-words labels for the strategy scorecard and autopilot "Why" column. Pure functions. */

const DASH = "—";

function words(text: string): string {
  return text.replace(/_/g, " ");
}

/** "no signal: adx_below_threshold" -> "No signal: adx below threshold". */
export function laneReasonLabel(reason: string | null | undefined): string {
  if (!reason) return DASH;
  const plain = words(reason).trim();
  return plain.charAt(0).toUpperCase() + plain.slice(1);
}

/** "+0.32R" / "-1.00R", or a dash when unknown. */
export function fmtR(value: number | null | undefined, signed = true): string {
  if (value === null || value === undefined) return DASH;
  const sign = signed && value > 0 ? "+" : "";
  return `${sign}${value.toFixed(2)}R`;
}

export function pctLabel(value: number | null | undefined): string {
  if (value === null || value === undefined) return DASH;
  return `${Math.round(value * 100)}%`;
}

export function fmtUsd(value: number): string {
  return `$${value.toFixed(2)}`;
}

/** The desk's reference capital for labels: "$20", or "$20.50" when not a whole number. */
export function fmtCapital(value: number): string {
  return Number.isInteger(value) ? `$${value}` : fmtUsd(value);
}

/** Mantine colour for an R value: teal above zero, red below, default otherwise. */
export function rColor(value: number | null | undefined): string | undefined {
  if (value === null || value === undefined || value === 0) return undefined;
  return value > 0 ? "teal" : "red";
}

/** PSR as a percentage, with how many more trades are needed for a firm verdict. */
export function confidenceLabel(
  psr: number | null | undefined,
  tradesNeeded: number | null | undefined,
): string {
  if (psr === null || psr === undefined) return "not enough trades yet";
  const base = pctLabel(psr);
  return tradesNeeded !== null && tradesNeeded !== undefined && tradesNeeded > 0
    ? `${base} (needs ~${tradesNeeded} more trades)`
    : base;
}

export function exitReasonLabel(reason: string): string {
  return words(reason);
}

function count(n: number, one: string, many: string): string {
  return `${n} ${n === 1 ? one : many}`;
}

/** Plain sentences about trades the numbers leave out or only estimate; empty when none. */
export function gapSentences(gaps: {
  unpriced: number;
  unresolved: number;
  estimated: number;
}): string[] {
  const out: string[] = [];
  if (gaps.unpriced > 0)
    out.push(
      `${count(gaps.unpriced, "trade has", "trades have")} no price and ${
        gaps.unpriced === 1 ? "is" : "are"
      } left out of the numbers.`,
    );
  if (gaps.unresolved > 0)
    out.push(`${count(gaps.unresolved, "trade", "trades")} could not be rebuilt.`);
  if (gaps.estimated > 0)
    out.push(
      `${count(gaps.estimated, "trade is", "trades are")} estimated from the journal (no exchange record).`,
    );
  return out;
}

/** A fee-gate multiple as shown to the owner: 8 -> "8×", 2.5 -> "2.5×". */
export function fmtMultiple(value: number): string {
  return `${Number.isInteger(value) ? value : value.toFixed(1)}\u00d7`;
}

/**
 * Why some trades do not count toward going live; empty when none depend on the research gate.
 * Promotion is judged only on trades that pass the live fee gate (`gate`, e.g. "8×") at `cap`.
 */
export function researchGateNote(
  gateTrades: number,
  refusedOther: number,
  cap: string,
  gate: string,
): string {
  if (gateTrades <= 0 && refusedOther <= 0) return "";
  const sentences: string[] = [];
  if (gateTrades > 0)
    sentences.push(`${count(gateTrades, "trade", "trades")} only passed the research gate.`);
  if (refusedOther > 0)
    sentences.push(
      `${refusedOther} other ${refusedOther === 1 ? "trade" : "trades"} would be refused at ${cap} (not placeable, or failing the ${gate} fee gate).`,
    );
  sentences.push("None of these count toward going live.");
  return sentences.join(" ");
}

/** Badge text for a trade admitted only under the research fee multiple: "research 3\u00d7". */
export function researchGateBadge(multiple: string | null | undefined): string | null {
  if (!multiple) return null;
  const n = Number(multiple);
  return `research ${Number.isFinite(n) ? n : multiple}\u00d7`;
}

const SKIP_LABELS: [keyof CurveSkipped, (cap: string) => string][] = [
  ["unplaceable", (cap) => `not placeable at ${cap}`],
  ["fee_gate", () => "refused by the fee gate"],
  ["unpriced", () => "without a price"],
  ["after_daily_stop", () => "after the daily loss stop"],
  ["after_weekly_stop", () => "after the weekly loss stop"],
  ["after_drawdown_stop", () => "after the drawdown stop"],
];

export interface CurveSkipped {
  unplaceable: number;
  fee_gate: number;
  unpriced: number;
  after_daily_stop: number;
  after_weekly_stop: number;
  after_drawdown_stop: number;
}

/** "Took 9 trades. Skipped 3: 2 not placeable at $20, 1 refused by the fee gate." */
export function curveSkipSummary(
  taken: number,
  skipped: number,
  reasons: CurveSkipped,
  cap: string,
): string {
  const took = `Took ${count(taken, "trade", "trades")}.`;
  if (skipped === 0) return `${took} Skipped none.`;
  const parts = SKIP_LABELS.filter(([key]) => reasons[key] > 0).map(
    ([key, label]) => `${reasons[key]} ${label(cap)}`,
  );
  return `${took} Skipped ${skipped}: ${parts.join(", ")}.`;
}

export const EMPTY_TRADES_TEXT =
  "No closed trades yet. Trades appear here as the autopilot takes them.";
