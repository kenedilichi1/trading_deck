/** Dollar-first risk presets and the $100 reality-check calculations.
 *
 * All numbers here are display & planning helpers. The actual risk enforcement always lives in
 * Python (`src/desk/risk/domain/`) and reads `config/risk.yaml`.
 */

import type { RiskChanges, SettingField } from "../api/types";

export interface RiskPreset {
  id: "very_careful" | "careful" | "standard";
  name: string;
  tagline: string;
  /** Percentages of account balance (also the exact dollar values at $100). */
  perTradePct: number;
  dailyPct: number;
  weeklyPct: number;
  maxDrawdownPct: number;
  maxRiskPct: number;
}

export const RISK_PRESETS: readonly RiskPreset[] = [
  {
    id: "very_careful",
    name: "Very careful",
    tagline: "Smallest losses while you learn how each strategy behaves.",
    perTradePct: 1,
    dailyPct: 3,
    weeklyPct: 5,
    maxDrawdownPct: 10,
    maxRiskPct: 1.5,
  },
  {
    id: "careful",
    name: "Careful",
    tagline: "Balanced limits that let most small-account demo trades through.",
    perTradePct: 2,
    dailyPct: 5,
    weeklyPct: 8,
    maxDrawdownPct: 15,
    maxRiskPct: 2.5,
  },
  {
    id: "standard",
    name: "Standard",
    tagline: "More room for normal market swings, still strictly capped.",
    perTradePct: 3,
    dailyPct: 6,
    weeklyPct: 10,
    maxDrawdownPct: 20,
    maxRiskPct: 3.5,
  },
];

export const SMALLEST_UNITS = 1000;
export const PIP_VALUE_AT_MIN_UNITS_USD = 0.1; // $0.10/pip for 1,000 units on USD-quoted pairs
export const TYPICAL_STOP_PIPS = [10, 20, 30] as const;

export function parseBalance(raw: string | number | null | undefined): number {
  const n = typeof raw === "number" ? raw : Number(raw ?? "");
  return Number.isFinite(n) && n > 0 ? n : 100;
}

export function dollarsFromPct(balance: number, pct: number): number {
  return (balance * pct) / 100;
}

export function formatDollars(amount: number, opts?: { signed?: boolean; exact?: boolean }): string {
  const abs = Math.abs(amount);
  const digits = opts?.exact ? 2 : abs >= 10 && Number.isInteger(Math.round(abs * 100) / 100) ? 0 : 2;
  const formatted = abs.toLocaleString("en-US", {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  });
  const sign = amount < 0 ? "−" : opts?.signed && amount > 0 ? "+" : "";
  return `${sign}$${formatted}`;
}

export function formatDollarsAndPct(balance: number, pct: number): string {
  const dollars = dollarsFromPct(balance, pct);
  return `${formatDollars(dollars, { exact: dollars < 10 && dollars % 1 !== 0 })} (${formatPct(pct)})`;
}

export function formatPct(pct: number): string {
  return `${Number(pct.toFixed(2))}%`;
}

export function readNumericField(fields: SettingField[], path: string): number | null {
  const field = fields.find((f) => f.path === path);
  if (field === undefined || field.value === null || Array.isArray(field.value)) return null;
  const n = Number(field.value);
  return Number.isFinite(n) ? n : null;
}

export function matchPreset(fields: SettingField[]): RiskPreset["id"] | "custom" {
  const perTrade = readNumericField(fields, "per_trade.risk_pct");
  const daily = readNumericField(fields, "loss_limits.daily_pct");
  const weekly = readNumericField(fields, "loss_limits.weekly_pct");
  const dd = readNumericField(fields, "loss_limits.max_drawdown_pct");
  for (const p of RISK_PRESETS) {
    if (perTrade === p.perTradePct && daily === p.dailyPct && weekly === p.weeklyPct && dd === p.maxDrawdownPct) {
      return p.id;
    }
  }
  return "custom";
}

/** Build the policy change payload for a preset, ensuring RiskPolicy cross-field rules stay valid
 * (risk_pct <= max_risk_pct and exposure.max_risk_per_currency_pct >= risk_pct). */
export function presetChanges(preset: RiskPreset, fields: SettingField[]): RiskChanges {
  const changes: RiskChanges = {};
  const current = (path: string) => readNumericField(fields, path);
  if (current("per_trade.risk_pct") !== preset.perTradePct) {
    changes["per_trade.risk_pct"] = String(preset.perTradePct);
  }
  const curMax = current("per_trade.max_risk_pct");
  if (curMax === null || curMax < preset.perTradePct) {
    changes["per_trade.max_risk_pct"] = String(Math.max(preset.maxRiskPct, preset.perTradePct));
  }
  if (current("loss_limits.daily_pct") !== preset.dailyPct) {
    changes["loss_limits.daily_pct"] = String(preset.dailyPct);
  }
  if (current("loss_limits.weekly_pct") !== preset.weeklyPct) {
    changes["loss_limits.weekly_pct"] = String(preset.weeklyPct);
  }
  if (current("loss_limits.max_drawdown_pct") !== preset.maxDrawdownPct) {
    changes["loss_limits.max_drawdown_pct"] = String(preset.maxDrawdownPct);
  }
  const curCurrency = current("exposure.max_risk_per_currency_pct");
  if (curCurrency === null || curCurrency < preset.perTradePct) {
    changes["exposure.max_risk_per_currency_pct"] = String(preset.perTradePct);
  }
  return changes;
}

export interface StopRow {
  pips: number;
  lossDollars: number;
  sharePct: number;
  allowed: boolean;
}

export interface RealityCheck {
  balance: number;
  riskPct: number;
  maxLossDollars: number;
  minTradeRiskRange: [number, number];
  rows: StopRow[];
  /** True when even the tightest typical 10-pip stop exceeds the dollar limit. */
  refusesAlmostAll: boolean;
  /** True when 10-pip fits but 20-30 pip stops may be skipped. */
  tight: boolean;
  summary: string;
}

export function buildRealityCheck(
  balance: number,
  riskPct: number,
  stopRange: readonly [number, number] = [10, 30],
): RealityCheck {
  const safeBalance = parseBalance(balance);
  const maxLossDollars = dollarsFromPct(safeBalance, riskPct);
  const rows: StopRow[] = TYPICAL_STOP_PIPS.map((pips) => {
    const lossDollars = pips * PIP_VALUE_AT_MIN_UNITS_USD;
    return {
      pips,
      lossDollars,
      sharePct: (lossDollars / safeBalance) * 100,
      allowed: lossDollars <= maxLossDollars + 1e-9,
    };
  });
  const minLoss = stopRange[0] * PIP_VALUE_AT_MIN_UNITS_USD;
  const maxLoss = stopRange[1] * PIP_VALUE_AT_MIN_UNITS_USD;
  const refusesAlmostAll = minLoss > maxLossDollars + 1e-9;
  const tight = !refusesAlmostAll && maxLoss > maxLossDollars + 1e-9;

  let summary: string;
  if (refusesAlmostAll) {
    summary = `With ${formatDollars(safeBalance)}, most strategies can't trade at ${formatDollars(maxLossDollars, { exact: true })} per trade: their stops are ${stopRange[0]}–${stopRange[1]} pips, and the smallest trade risks ${formatDollars(minLoss)}–${formatDollars(maxLoss)}.`;
  } else if (tight) {
    summary = `With ${formatDollars(safeBalance)} and ${formatDollars(maxLossDollars, { exact: true })} per trade, tight stops (${stopRange[0]} pips) fit, but wider stops (up to ${stopRange[1]} pips) will be skipped to protect you.`;
  } else {
    summary = `With ${formatDollars(safeBalance)} and ${formatDollars(maxLossDollars, { exact: true })} per trade, typical ${stopRange[0]}–${stopRange[1]} pip stops fit comfortably within your limit.`;
  }
  return {
    balance: safeBalance,
    riskPct,
    maxLossDollars,
    minTradeRiskRange: [minLoss, maxLoss],
    rows,
    refusesAlmostAll,
    tight,
    summary,
  };
}

export type TradeabilityStatus = "ready" | "tight" | "blocked" | "trading_off";

export interface TradeabilityResult {
  status: TradeabilityStatus;
  label: string;
  explanation: string;
}

export function strategyTradeability(
  balance: number,
  riskPct: number | null,
  leverageSet: boolean,
  stopRange: readonly [number, number],
): TradeabilityResult {
  if (!leverageSet) {
    return {
      status: "trading_off",
      label: "Trading is turned off",
      explanation: "Go to My money & risk → Advanced and turn trading on before running live or practice trades.",
    };
  }
  if (riskPct === null || riskPct <= 0) {
    return {
      status: "blocked",
      label: "Limits not set",
      explanation: "Choose a risk preset in My money & risk to see whether this strategy can trade.",
    };
  }
  const check = buildRealityCheck(balance, riskPct, stopRange);
  if (check.refusesAlmostAll) {
    return {
      status: "blocked",
      label: "Too big for your limit",
      explanation: `Needs at least ${formatDollars(check.minTradeRiskRange[0], { exact: true })} per trade; your limit is ${formatDollars(check.maxLossDollars, { exact: true })}.`,
    };
  }
  if (check.tight) {
    return {
      status: "tight",
      label: "Some trades skipped",
      explanation: `Wide stops up to ${formatDollars(check.minTradeRiskRange[1], { exact: true })} will be skipped when over your ${formatDollars(check.maxLossDollars, { exact: true })} limit.`,
    };
  }
  return {
    status: "ready",
    label: "Fits your limit",
    explanation: `Typical trades risk ${formatDollars(check.minTradeRiskRange[0])}–${formatDollars(check.minTradeRiskRange[1])}, within your ${formatDollars(check.maxLossDollars, { exact: true })} limit.`,
  };
}

/** True when the only change in a preview is enabling trading (setting leverage from unset). */
export function isOnlyEnablingTrading(
  changes: { field: string; old: unknown; new: unknown }[],
): boolean {
  return (
    changes.length === 1 &&
    changes[0]?.field === "leverage.max_leverage" &&
    changes[0].old === null &&
    changes[0].new !== null
  );
}
