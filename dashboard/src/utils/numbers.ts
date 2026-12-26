

/** Display maths for prices and time. Pure; nothing here is used for order sizes. */

const MIN_MS = 60_000;
const HOUR_MS = 3_600_000;
const DAY_MS = 86_400_000;

/** One pip: 0.01 for yen pairs, 0.0001 for the rest. Accepts "EURUSD" or "EUR/USD". */
export function pipSize(symbol: string): number {
  return symbol.replace("/", "").toUpperCase().endsWith("JPY") ? 0.01 : 0.0001;
}

function pipDecimals(symbol: string): number {
  return pipSize(symbol) === 0.01 ? 2 : 4;
}

/** A price split so the pip digits can be shown large and the fractional pip small. */
export function splitPrice(
  value: string | number,
  precision: number,
  symbol: string,
): { head: string; pipette: string } {
  const text = Number(value).toFixed(precision);
  const cut = text.length - Math.max(0, precision - pipDecimals(symbol));
  return { head: text.slice(0, cut), pipette: text.slice(cut) };
}

/** Signed distance from `from` to `to` in pips. */
export function pipsBetween(from: number, to: number, symbol: string): number {
  return (to - from) / pipSize(symbol);
}

/** "just now", "15 min ago", "3 h ago", "3 d ago", or a countdown such as "in 2 h 10 min". */
export function relativeTime(iso: string, now: Date): string {
  const diff = Date.parse(iso) - now.getTime();
  const abs = Math.abs(diff);
  if (diff <= 0) {
    if (abs < MIN_MS) return "just now";
    if (abs < HOUR_MS) return `${Math.floor(abs / MIN_MS)} min ago`;
    if (abs < 2 * DAY_MS) return `${Math.floor(abs / HOUR_MS)} h ago`;
    return `${Math.floor(abs / DAY_MS)} d ago`;
  }
  if (abs < MIN_MS) return "in under a minute";
  if (abs < HOUR_MS) return `in ${Math.floor(abs / MIN_MS)} min`;
  if (abs < 2 * DAY_MS) {
    const h = Math.floor(abs / HOUR_MS);
    const m = Math.floor((abs % HOUR_MS) / MIN_MS);
    return m === 0 ? `in ${h} h` : `in ${h} h ${m} min`;
  }
  return `in ${Math.floor(abs / DAY_MS)} d`;
}
