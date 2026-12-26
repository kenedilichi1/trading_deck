import { barSpanMs } from "./timeframes";

/** Forex sessions by UTC hour. They overlap in real life; the London and New York overlap is
 * shown as its own band because it is usually the busiest time. */
export type SessionName = "asia" | "london" | "overlap" | "newyork" | "quiet";

export const SESSION_LABEL: Record<Exclude<SessionName, "quiet">, string> = {
  asia: "Asia",
  london: "London",
  overlap: "London + New York",
  newyork: "New York",
};

export const SESSION_COLOR: Record<SessionName, string> = {
  asia: "rgba(76, 110, 245, 0.10)",
  london: "rgba(250, 176, 5, 0.10)",
  overlap: "rgba(32, 201, 151, 0.13)",
  newyork: "rgba(190, 75, 219, 0.10)",
  quiet: "transparent",
};

export function sessionOf(iso: string): SessionName {
  const hour = new Date(iso).getUTCHours();
  if (hour >= 22 || hour < 7) return "asia";
  if (hour < 12) return "london";
  if (hour < 16) return "overlap";
  if (hour < 21) return "newyork";
  return "quiet";
}

/** One full-height coloured column per bar, for a background histogram. Only drawn when a bar
 * is shorter than the sessions (one hour or less). */
export function sessionBands(
  bars: { time: string }[],
  timeframe: string,
): { time: string; value: number; color: string }[] {
  if (barSpanMs(timeframe, 1) > 3_600_000) return [];
  return bars.map((b) => ({
    time: b.time,
    value: 1,
    color: SESSION_COLOR[sessionOf(b.time)],
  }));
}

export interface SessionRun {
  from: string;
  to: string;
  color: string;
}

/** Neighbouring bars of the same session joined into one stretch, so the chart can paint a single
 * background shape. A run breaks where bars are more than three bar-lengths apart (a weekend). */
export function mergeRuns(bands: { time: string; value?: number; color: string }[], timeframe: string): SessionRun[] {
  const maxGap = barSpanMs(timeframe, 3);
  const runs: SessionRun[] = [];
  let last: SessionRun | null = null;
  let lastMs = 0;
  for (const b of bands) {
    const ms = Date.parse(b.time);
    if (b.color === "transparent") {
      last = null;
      continue;
    }
    if (last && last.color === b.color && ms - lastMs <= maxGap) {
      last.to = b.time;
    } else {
      last = { from: b.time, to: b.time, color: b.color };
      runs.push(last);
    }
    lastMs = ms;
  }
  return runs;
}
