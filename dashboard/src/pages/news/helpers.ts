import type {
  CalendarEventView,
  IntelligenceSummaryResponse,
  ShockView,
} from "@/api/types";

export const PAIRS = ["EURUSD", "GBPUSD", "AUDUSD", "USDJPY"] as const;

export const CURRENCIES = ["", "EUR", "USD", "GBP", "AUD", "JPY"] as const;

export const MAX_CALENDAR_UPLOAD_BYTES = 5 * 1024 * 1024;

export function shockColor(level: ShockView["level"]): string {
  switch (level) {
    case "severe":
      return "red";
    case "elevated":
      return "yellow";
    case "none":
      return "teal";
  }
}

export function shockLabel(level: ShockView["level"]): string {
  switch (level) {
    case "severe":
      return "Severe";
    case "elevated":
      return "Elevated";
    case "none":
      return "Calm";
  }
}

export function impactColor(impact: CalendarEventView["impact"]): string {
  switch (impact) {
    case "high":
      return "red";
    case "medium":
      return "yellow";
    case "low":
      return "gray";
  }
}

export function formatMetricNumber(
  value: number | null | undefined,
  unit: string,
): string {
  if (value === null || value === undefined) return "—";
  return unit ? `${value}${unit}` : String(value);
}

export function isCompletelyEmpty(
  summary: IntelligenceSummaryResponse,
): boolean {
  return Object.values(summary.counts).every((count) => count === 0);
}
