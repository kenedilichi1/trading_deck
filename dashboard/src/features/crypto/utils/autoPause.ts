import { fmtR } from "@/features/crypto/utils/scorecard";
import { utcLabel } from "@/utils/utcLabel";
import type { CryptoStrategyPauseRow } from "@/types/crypto";

export const RESUME_WORD = "RESUME";
export const NOT_EVALUATED_TEXT = "not evaluated: trade history incomplete";

export function pauseRuleText(maxDrawdownR: number, minTrades: number): string {
  return `A strategy is paused if it falls ${String(maxDrawdownR)}R below its peak, or its average is still negative after ${String(minTrades)} trades. A paused strategy can still close its open trade but opens no new ones.`;
}

/**
 * The current drawdown against the rule's limit, e.g. "3.2R of 10R". The limit is the response's
 * `max_drawdown_r`; a row's own `max_drawdown_r` is its deepest fall so far, not the limit.
 */
export function drawdownText(row: CryptoStrategyPauseRow, limitR: number): string {
  if (row.drawdown_r === null) return "—";
  return `${String(Number(row.drawdown_r.toFixed(1)))}R of ${String(limitR)}R`;
}

/** Expectancy, with how many more trades the rule waits for before it judges it. */
export function expectancyText(row: CryptoStrategyPauseRow, minTrades: number): string {
  if (row.expectancy_r === null) return "—";
  const r = fmtR(row.expectancy_r);
  const left = minTrades - (row.trades_since_resume ?? 0);
  return left > 0 ? `${r} (needs ${String(minTrades)} trades, ${String(left)} to go)` : r;
}

/** "trade history unavailable since 1 Jan 08:00 UTC · 6 bars unjudged · lifts by itself …" */
export function holdText(row: CryptoStrategyPauseRow): string {
  const since = row.unjudged_since ? ` since ${utcLabel(row.unjudged_since)}` : "";
  const bars = `${String(row.failed_checks)} ${row.failed_checks === 1 ? "bar" : "bars"} unjudged`;
  return `trade history unavailable${since} · ${bars} · lifts by itself when the history can be read again`;
}

/** "incl. 2 unpriced counted as −1R", or empty when none were assumed. */
export function assumedLossText(row: CryptoStrategyPauseRow): string {
  const n = row.assumed_loss_trades ?? 0;
  return n > 0 ? `incl. ${String(n)} unpriced counted as \u22121R` : "";
}

export function canConfirmResume(word: string, reason: string): boolean {
  return word === RESUME_WORD && reason.trim() !== "";
}
