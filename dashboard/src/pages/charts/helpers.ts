import { type ChartBarsQuery, type LiveTimeframe } from "@/api/client";
import type { BarsView } from "@/api/types";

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

export function startIndexFor(total: number): number {
  if (total <= 2) return total;
  return Math.max(1, Math.min(50, Math.floor(total / 3)));
}

export function formatBarTime(iso: string): string {
  return iso.replace("T", " ").replace("Z", " UTC");
}

export function mergeBars(
  existing: BarsView["bars"],
  incoming: BarsView["bars"],
): BarsView["bars"] {
  const byTime = new Map<string, BarsView["bars"][number]>();
  for (const bar of existing) byTime.set(bar.time, bar);
  for (const bar of incoming) byTime.set(bar.time, bar);
  return [...byTime.values()].sort((a, b) => a.time.localeCompare(b.time));
}

export function bucketStartIso(tickIso: string, tf: LiveTimeframe): string {
  const ms = Date.parse(tickIso);
  const d = new Date(ms);
  if (tf === "MN1") {
    return new Date(Date.UTC(d.getUTCFullYear(), d.getUTCMonth(), 1))
      .toISOString()
      .replace(".000Z", "Z");
  }
  if (tf === "W1") {
    const day = d.getUTCDay();
    const diff = day === 0 ? 6 : day - 1;
    return new Date(
      Date.UTC(d.getUTCFullYear(), d.getUTCMonth(), d.getUTCDate() - diff),
    )
      .toISOString()
      .replace(".000Z", "Z");
  }
  const periodMs: Record<Exclude<LiveTimeframe, "W1" | "MN1">, number> = {
    M1: 60_000,
    M5: 300_000,
    M15: 900_000,
    H1: 3_600_000,
    H4: 14_400_000,
    D1: 86_400_000,
  };
  const step = periodMs[tf];
  return new Date(Math.floor(ms / step) * step)
    .toISOString()
    .replace(".000Z", "Z");
}

export function applyTickToBars(
  bars: BarsView["bars"],
  tickIso: string,
  priceStr: string,
  tf: LiveTimeframe,
  precision: number,
): BarsView["bars"] {
  const bucket = bucketStartIso(tickIso, tf);
  const px = Number(priceStr);
  if (!Number.isFinite(px)) return bars;
  const formatted = px.toFixed(precision);
  const last = bars.at(-1);
  if (!last || last.time < bucket) {
    return [
      ...bars,
      {
        time: bucket,
        open: formatted,
        high: formatted,
        low: formatted,
        close: formatted,
        volume: 1,
      },
    ];
  }
  if (last.time !== bucket) return bars;
  const nextHigh = Math.max(Number(last.high), px).toFixed(precision);
  const nextLow = Math.min(Number(last.low), px).toFixed(precision);
  return [
    ...bars.slice(0, -1),
    {
      ...last,
      high: nextHigh,
      low: nextLow,
      close: formatted,
      volume: last.volume + 1,
    },
  ];
}

/** The pair, strategy and timeframes asked for in the address (?symbol=&strategy=&timeframe=). */
export function initialChartState(params: URLSearchParams) {
  const rawTf = params.get("timeframe")?.trim().toUpperCase() ?? "";
  const stored =
    STORED_TIMEFRAMES.find((t) => t.value === rawTf)?.value ?? "H1";
  const live = LIVE_TIMEFRAMES.find((t) => t.value === rawTf)?.value ?? "M15";
  return {
    symbol: params.get("symbol")?.trim().toUpperCase() || "EURUSD",
    strategy: params.get("strategy")?.trim() ?? "",
    storedTimeframe: stored,
    liveTimeframe: live,
  };
}
