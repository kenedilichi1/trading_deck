import { fmtR } from "@/features/crypto/utils/scorecard";

export const SHADOW_LEGEND =
  "Negative R here means the blocked trade would have lost — the rule saved you money.";

export const SHADOW_EMPTY_TEXT =
  "No blocked signals yet. Signals the rules stop will appear here and be scored as the market moves.";

/** Colour by the owner's outcome: a negative average means the rule saved money (teal), a positive one cost money (red). */
export function shadowRColor(avgNetR: number | null | undefined): string | undefined {
  if (avgNetR === null || avgNetR === undefined || avgNetR === 0) return undefined;
  return avgNetR < 0 ? "teal" : "red";
}

/** A blocked signal's net R, or "waiting for bars" until it has been scored. */
export function shadowNetLabel(status: "pending" | "resolved", netR: number | null): string {
  if (status === "pending" || netR === null) return "waiting for bars";
  return fmtR(netR, false);
}

/** The kill switch blocks for safety, not for a rule's merit, so its R is never a saved-or-cost verdict. */
const SAFETY_STOPS: ReadonlySet<string> = new Set(["kill_switch", "loss_limit"]);

/** Safety stops (the kill switch, loss limits) protect the account; they are never judged. */
export function isSafetyStop(reason: string): boolean {
  return SAFETY_STOPS.has(reason);
}

export function shadowReasonColor(
  reason: string,
  avgNetR: number | null | undefined,
): string | undefined {
  return isSafetyStop(reason) ? undefined : shadowRColor(avgNetR);
}
