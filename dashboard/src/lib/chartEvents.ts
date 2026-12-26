import type { CalendarEventView, NewsItemView } from "../api/types";
import type { ChartMarker } from "../components/CandleChart";
import { barSpanMs } from "./timeframes";

const SEVERE = "#e03131";
const WARN = "#f59f00";
const MAX_EVENTS = 60;

export interface ChartEvent {
  /** When it happened (calendar time or publication time). */
  time: string;
  /** The bar it sits on. */
  barTime: string;
  severity: "severe" | "elevated";
  currency: string;
  title: string;
  kind: "calendar" | "news";
}

function pairCurrencies(symbol: string): string[] {
  const s = symbol.replace("/", "").toUpperCase();
  return [s.slice(0, 3), s.slice(3, 6)];
}

/** Events of the pair's two currencies that fall inside the bars on the chart, newest first.
 * Low-impact releases and normal headlines are left out. */
export function chartEvents(
  input: { calendar: CalendarEventView[]; news: NewsItemView[] },
  symbol: string,
  bars: { time: string }[],
  timeframe: string,
): ChartEvent[] {
  const first = bars[0];
  const last = bars.at(-1);
  if (!first || !last) return [];
  const currencies = pairCurrencies(symbol);
  const start = Date.parse(first.time);
  const end = Date.parse(last.time) + barSpanMs(timeframe, 1);

  const snap = (iso: string): string | null => {
    const t = Date.parse(iso);
    if (t < start || t >= end) return null;
    let found: string | null = null;
    for (const b of bars) {
      if (Date.parse(b.time) <= t) found = b.time;
      else break;
    }
    return found;
  };

  const out: ChartEvent[] = [];
  for (const e of input.calendar) {
    if (e.impact === "low" || !currencies.includes(e.currency)) continue;
    const barTime = snap(e.scheduled_at);
    if (barTime === null) continue;
    out.push({
      time: e.scheduled_at,
      barTime,
      severity: e.impact === "high" ? "severe" : "elevated",
      currency: e.currency,
      title: e.title,
      kind: "calendar",
    });
  }
  for (const n of input.news) {
    const currency = n.currencies.find((c) => currencies.includes(c));
    if (n.severity === "normal" || currency === undefined) continue;
    const barTime = snap(n.published_at);
    if (barTime === null) continue;
    out.push({
      time: n.published_at,
      barTime,
      severity: n.severity === "severe" ? "severe" : "elevated",
      currency,
      title: n.title,
      kind: "news",
    });
  }
  return out.sort((a, b) => Date.parse(b.time) - Date.parse(a.time)).slice(0, MAX_EVENTS);
}

/** A short mark per event on the chart: "!!" (big) or "!" and the currency. The headline is in
 * the list under the chart, so nothing long sits on top of the candles. */
export function eventMarkers(
  input: { calendar: CalendarEventView[]; news: NewsItemView[] },
  symbol: string,
  bars: { time: string }[],
  timeframe: string,
): ChartMarker[] {
  return chartEvents(input, symbol, bars, timeframe)
    .reverse()
    .map((e) => ({
      time: e.barTime,
      position: "aboveBar" as const,
      shape: "circle" as const,
      color: e.severity === "severe" ? SEVERE : WARN,
      text: `${e.severity === "severe" ? "!!" : "!"} ${e.currency}`,
    }));
}
