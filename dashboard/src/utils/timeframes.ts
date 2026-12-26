

const MINUTES: Record<string, number> = {
  M1: 1,
  M5: 5,
  M15: 15,
  H1: 60,
  H4: 240,
  D1: 1440,
  W1: 10080,
  MN1: 43200,
};

/** The span of `bars` bars of this timeframe, in milliseconds (an hour if unknown). */
export function barSpanMs(timeframe: string, bars: number): number {
  return (MINUTES[timeframe] ?? 60) * 60_000 * bars;
}

/** An ISO window of `before` and `after` bars around `iso`. */
export function windowAround(
  iso: string,
  timeframe: string,
  before: number,
  after: number,
): { start: string; end: string } {
  const at = Date.parse(iso);
  return {
    start: new Date(at - barSpanMs(timeframe, before)).toISOString(),
    end: new Date(at + barSpanMs(timeframe, after)).toISOString(),
  };
}
