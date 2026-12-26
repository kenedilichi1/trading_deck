import type { CalendarEventView, NewsItemView } from "../api/types";
import type { ChartMarker } from "../components/CandleChart";
import { barSpanMs } from "./timeframes";

const SEVERE = "#e03131";
const WARN = "#f59f00";
const MAX_MARKERS = 60;

function pairCurrencies(symbol: string): string[] {
  const s = symbol.replace("/", "").toUpperCase();
  return [s.slice(0, 3), s.slice(3, 6)];
}

function clip(text: string): string {
  return text.length > 30 ? `${text.slice(0, 29)}…` : text;
}

/** News and calendar events as markers on the bar they fell in, coloured by severity. The
 * "!" / "!!" in the text carries the severity for anyone who cannot tell the colours apart. */
export function eventMarkers(
  input: { calendar: CalendarEventView[]; news: NewsItemView[] },
  symbol: string,
  bars: { time: string }[],
  timeframe: string,
): ChartMarker[] {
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

  const out: { at: number; marker: ChartMarker }[] = [];
  for (const e of input.calendar) {
    if (e.impact === "low" || !currencies.includes(e.currency)) continue;
    const time = snap(e.scheduled_at);
    if (time === null) continue;
    const severe = e.impact === "high";
    out.push({
      at: Date.parse(e.scheduled_at),
      marker: {
        time,
        position: "aboveBar",
        shape: "circle",
        color: severe ? SEVERE : WARN,
        text: `${severe ? "!!" : "!"} ${e.currency} ${clip(e.title)}`,
      },
    });
  }
  for (const n of input.news) {
    if (
      n.severity === "normal" ||
      !n.currencies.some((c) => currencies.includes(c))
    )
      continue;
    const time = snap(n.published_at);
    if (time === null) continue;
    const severe = n.severity === "severe";
    out.push({
      at: Date.parse(n.published_at),
      marker: {
        time,
        position: "aboveBar",
        shape: "circle",
        color: severe ? SEVERE : WARN,
        text: `${severe ? "!!" : "!"} ${clip(n.title)}`,
      },
    });
  }
  return out
    .sort((a, b) => a.at - b.at)
    .slice(-MAX_MARKERS)
    .map((x) => x.marker);
}
