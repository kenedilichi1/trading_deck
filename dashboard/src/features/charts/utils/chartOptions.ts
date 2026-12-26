import type { ChartBarsQuery, LiveTimeframe } from "@/types/charts";

export const STORED_TIMEFRAMES: {
  label: string;
  value: NonNullable<ChartBarsQuery["timeframe"]>;
}[] = [
  { label: "M15", value: "M15" },
  { label: "H1", value: "H1" },
  { label: "H4", value: "H4" },
  { label: "D1", value: "D1" },
];

export const LIVE_TIMEFRAMES: { label: string; value: LiveTimeframe }[] = [
  { label: "M1", value: "M1" },
  { label: "M5", value: "M5" },
  { label: "M15", value: "M15" },
  { label: "H1", value: "H1" },
  { label: "H4", value: "H4" },
  { label: "D1", value: "D1" },
  { label: "W1", value: "W1" },
  { label: "MN1", value: "MN1" },
];

export const INDICATOR_OPTIONS = [
  { label: "EMA 20", value: "ema_20" },
  { label: "EMA 50", value: "ema_50" },
  { label: "EMA 200", value: "ema_200" },
  { label: "SMA 200", value: "sma_200" },
  { label: "Bollinger (20, 2)", value: "bollinger" },
  { label: "Donchian (20)", value: "donchian_20" },
];

export const LIMIT_OPTIONS = [
  { label: "150 bars", value: "150" },
  { label: "300 bars", value: "300" },
  { label: "500 bars", value: "500" },
  { label: "1000 bars", value: "1000" },
];

export const SPEED_MS: Record<string, number> = {
  "1": 600,
  "2": 300,
  "5": 120,
  "10": 60,
};

export const SPEED_OPTIONS = [
  { label: "1×", value: "1" },
  { label: "2×", value: "2" },
  { label: "5×", value: "5" },
  { label: "10×", value: "10" },
];
