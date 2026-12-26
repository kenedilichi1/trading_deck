import { barSpanMs } from "./timeframes";

/** How current a chart's newest price is, in words the owner can read at a glance. */
export type Freshness = {
  level: "fresh" | "closed" | "stale" | "none";
  text: string;
};

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const HOUR_MS = 3_600_000;
const DAY_MS = 86_400_000;
const STORED_STALE_AFTER_DAYS = 3;

function utcDay(date: Date): string {
  return `${date.getUTCDate()} ${MONTHS[date.getUTCMonth()]}`;
}

function utcMoment(date: Date): string {
  const hh = String(date.getUTCHours()).padStart(2, "0");
  const mm = String(date.getUTCMinutes()).padStart(2, "0");
  return `${utcDay(date)} ${hh}:${mm} UTC`;
}

function age(ms: number): string {
  if (ms < HOUR_MS) return `${Math.max(0, Math.floor(ms / 60_000))} min`;
  if (ms < 2 * DAY_MS) return `${Math.floor(ms / HOUR_MS)} h`;
  return `${Math.floor(ms / DAY_MS)} d`;
}

/** The FX week: closed from Friday 22:00 UTC to Sunday 22:00 UTC. */
function fxClosed(now: Date): boolean {
  const day = now.getUTCDay();
  const minutes = now.getUTCHours() * 60 + now.getUTCMinutes();
  return (day === 5 && minutes >= 22 * 60) || day === 6 || (day === 0 && minutes < 22 * 60);
}

/** Is the newest live bar the current one, or is the market shut, or has the feed stopped? */
export function describeFreshness(lastBarIso: string | null, now: Date, timeframe: string): Freshness {
  if (!lastBarIso) return { level: "none", text: "No bars yet" };
  const last = new Date(lastBarIso);
  const ageMs = now.getTime() - last.getTime();
  const when = utcMoment(last);
  if (fxClosed(now)) {
    return {
      level: "closed",
      text: `Market closed for the weekend. Last bar ${when}, ${age(ageMs)} ago`,
    };
  }
  if (ageMs <= 2 * barSpanMs(timeframe, 1) + 5 * 60_000) {
    return { level: "fresh", text: `Last bar ${when}` };
  }
  return {
    level: "stale",
    text: `Last bar ${when}, ${age(ageMs)} ago: no newer bars from the broker yet`,
  };
}

/** Where the stored (downloaded) history ends, and whether that is long ago. */
export function describeStoredHistory(lastBarIso: string | null, now: Date): Freshness {
  if (!lastBarIso) return { level: "none", text: "Nothing stored yet" };
  const last = new Date(lastBarIso);
  const days = Math.floor((now.getTime() - last.getTime()) / DAY_MS);
  const ends = `${utcDay(last)} ${last.getUTCFullYear()}`;
  if (days > STORED_STALE_AFTER_DAYS) {
    return {
      level: "stale",
      text: `Stored history ends ${ends} (${days} days ago), so this is not the current price. Fetch newer bars under Data.`,
    };
  }
  return { level: "fresh", text: `Stored history ends ${ends}` };
}
