import type { PolicyChange, SettingField } from "@/types/api";
import { pairLabel } from "@/utils/plainEnglish";
import { formatDollarsAndPct } from "@/utils/riskMath";

export const PERCENT_PATHS = new Set([
  "per_trade.risk_pct",
  "per_trade.max_risk_pct",
  "loss_limits.daily_pct",
  "loss_limits.weekly_pct",
  "loss_limits.max_drawdown_pct",
  "exposure.max_risk_per_currency_pct",
]);

export function friendlyChangeValue(
  field: string,
  value: PolicyChange["old"],
  balance: number,
): string {
  if (value === null)
    return field === "leverage.max_leverage" ? "Off" : "Not set";
  if (Array.isArray(value)) return value.map(pairLabel).join(", ");
  if (PERCENT_PATHS.has(field))
    return formatDollarsAndPct(balance, Number(value));
  if (field === "leverage.max_leverage") return `${value}x cap`;
  if (field === "exposure.max_open_trades") return `${value} trades`;
  if (field.startsWith("news_blackout.minutes_")) return `${value} min`;
  if (field === "shock.elevated_size_multiplier")
    return `${Math.round(Number(value) * 100)}% size`;
  return String(value);
}

export function friendlyFieldLabel(field: string, fallback: string): string {
  switch (field) {
    case "per_trade.risk_pct":
      return "Max loss per trade";
    case "per_trade.max_risk_pct":
      return "Hard ceiling per trade";
    case "loss_limits.daily_pct":
      return "Max loss per day";
    case "loss_limits.weekly_pct":
      return "Max loss per week";
    case "loss_limits.max_drawdown_pct":
      return "Stop everything when down";
    case "exposure.max_risk_per_currency_pct":
      return "Max risk per currency";
    case "exposure.max_open_trades":
      return "Trades open at once";
    case "news_blackout.impact":
      return "News pause level";
    case "news_blackout.minutes_before":
      return "Pause before news";
    case "news_blackout.minutes_after":
      return "Pause after news";
    case "shock.elevated_size_multiplier":
      return "Size during market shocks";
    case "leverage.max_leverage":
      return "Trading switch (leverage cap)";
    case "allowed_pairs":
      return "Currency pairs";
    default:
      return fallback;
  }
}

export function readPairs(fields: SettingField[]): string[] {
  const f = fields.find((x) => x.path === "allowed_pairs");
  return Array.isArray(f?.value) ? f.value : [];
}

export function readChoice(
  fields: SettingField[],
  path: string,
  fallback: string,
): string {
  const f = fields.find((x) => x.path === path);
  return typeof f?.value === "string" ? f.value : fallback;
}
