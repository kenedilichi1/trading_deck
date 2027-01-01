import { fmtR } from "@/features/crypto/utils/scorecard";
import type { CryptoStrategyPauseRow } from "@/types/crypto";

export const RESUME_WORD = "RESUME";
export const NOT_EVALUATED_TEXT = "not evaluated: trade history incomplete";

export function pauseRuleText(maxDrawdownR: number, minTrades: number): string {
  return `A strategy is paused if it falls ${String(maxDrawdownR)}R below its peak, or its average is still negative after ${String(minTrades)} trades. A paused strategy can still close its open trade but opens no new ones.`;
}

/** The current drawdown against the limit, e.g. "3.2R of 10R". */
export function drawdownText(row: CryptoStrategyPauseRow): string {
  if (row.drawdown_r === null) return "—";
  return `${String(Number(row.drawdown_r.toFixed(1)))}R of ${String(row.max_drawdown_r ?? "?")}R`;
}

/** Expectancy, with how many more trades the rule waits for before it judges it. */
export function expectancyText(row: CryptoStrategyPauseRow, minTrades: number): string {
  if (row.expectancy_r === null) return "—";
  const r = fmtR(row.expectancy_r);
  const left = minTrades - (row.trades_since_resume ?? 0);
  return left > 0 ? `${r} (needs ${String(minTrades)} trades, ${String(left)} to go)` : r;
}

export function canConfirmResume(word: string, reason: string): boolean {
  return word === RESUME_WORD && reason.trim() !== "";
}
