import type { AccountMode, Overview, RiskSettingsView } from "@/types/api";
import { readNumericField } from "@/utils/riskMath";
import type { DeskStatus } from "@/types/shell";

/** Live if ANY source says live: a practice run on screen must never hide a live account. */
export function deriveMode(
  overview: Overview | null,
  risk: RiskSettingsView | null,
  brokerMode: string | null,
): AccountMode {
  const modeField = risk?.fields.find((f) => f.path === "account_mode")?.value;
  if (
    overview?.account_mode === "live" ||
    modeField === "live" ||
    brokerMode === "live"
  )
    return "live";
  return overview?.account_mode ?? "demo";
}

export function deriveStatus(
  overview: Overview | null,
  risk: RiskSettingsView | null,
  mode: AccountMode,
): { status: DeskStatus; text: string } {
  if (overview?.kill_switch.engaged) {
    const why = overview.kill_switch.reason
      ? ` (${overview.kill_switch.reason})`
      : "";
    return {
      status: "stopped",
      text: `Stopped: trading is paused${why}. Open trades keep their stop-loss.`,
    };
  }
  if (risk && !risk.valid) {
    return {
      status: "attention",
      text: "Needs attention: your safety settings file could not be read. Open My money & risk to check it.",
    };
  }
  if (
    risk &&
    risk.fields.some(
      (f) => f.path === "leverage.max_leverage" && f.value === null,
    )
  ) {
    return {
      status: "attention",
      text: "Needs attention: trading is currently turned off. Finish Get started or open My money & risk → Advanced.",
    };
  }
  const riskPct = risk
    ? readNumericField(risk.fields, "per_trade.risk_pct")
    : null;
  const presetLabel =
    riskPct === 1
      ? "very careful"
      : riskPct === 2
        ? "careful"
        : riskPct === 3
          ? "standard"
          : "custom";
  return {
    status: "ready",
    text:
      mode === "live"
        ? `Ready: live on real money with ${presetLabel} limits.`
        : `Ready: practising on demo with ${presetLabel} limits.`,
  };
}
