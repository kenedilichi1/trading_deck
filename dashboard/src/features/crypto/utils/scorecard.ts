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

export const EMPTY_TRADES_TEXT =
  "No closed trades yet. Trades appear here as the autopilot takes them.";
