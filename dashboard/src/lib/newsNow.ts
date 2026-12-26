import type { CalendarEventView, IntelligenceSummaryResponse, NewsItemView } from "@/api/types";

export type ShockLevel = "none" | "elevated" | "severe";

export interface CurrencyShock {
  currency: string;
  level: ShockLevel;
  reasons: string[];
  inBlackout: boolean;
}

const LEVEL_RANK: Record<ShockLevel, number> = { none: 0, elevated: 1, severe: 2 };

/** One entry per currency across all the pairs: the worst level seen, any blackout, worst first. */
export function currencyShocks(summaries: IntelligenceSummaryResponse[]): CurrencyShock[] {
  const byCurrency = new Map<string, CurrencyShock>();
  const add = (currency: string, level: ShockLevel, reasons: string[], blackout: boolean) => {
    const seen = byCurrency.get(currency);
    if (!seen) {
      byCurrency.set(currency, { currency, level, reasons: [...reasons], inBlackout: blackout });
      return;
    }
    if (LEVEL_RANK[level] > LEVEL_RANK[seen.level]) {
      seen.level = level;
      seen.reasons = [...reasons];
    }
    seen.inBlackout ||= blackout;
  };
  for (const s of summaries) {
    const snap = s.snapshot;
    add(snap.base_shock.currency, snap.base_shock.level, snap.base_shock.reasons, snap.base_blackout);
    add(snap.quote_shock.currency, snap.quote_shock.level, snap.quote_shock.reasons, snap.quote_blackout);
  }
  return [...byCurrency.values()].sort(
    (a, b) => LEVEL_RANK[b.level] - LEVEL_RANK[a.level] || a.currency.localeCompare(b.currency),
  );
}

export interface BlackoutWindow {
  currency: string;
  event: CalendarEventView;
  state: "active" | "upcoming";
  startsAt: Date;
  endsAt: Date;
}

export interface BlackoutRule {
  impact: "low" | "medium" | "high";
  minutesBefore: number;
  minutesAfter: number;
}

const IMPACT_RANK = { low: 0, medium: 1, high: 2 } as const;
const MIN_MS = 60_000;

/** The pauses around events the risk settings care about: the ones running now and those ahead. */
export function blackoutWindows(
  events: CalendarEventView[],
  now: Date,
  rule: BlackoutRule,
): BlackoutWindow[] {
  const windows: BlackoutWindow[] = [];
  for (const event of events) {
    if (IMPACT_RANK[event.impact] < IMPACT_RANK[rule.impact]) continue;
    const at = Date.parse(event.scheduled_at);
    const startsAt = new Date(at - rule.minutesBefore * MIN_MS);
    const endsAt = new Date(at + rule.minutesAfter * MIN_MS);
    if (endsAt.getTime() <= now.getTime()) continue;
    windows.push({
      currency: event.currency,
      event,
      state: startsAt.getTime() <= now.getTime() ? "active" : "upcoming",
      startsAt,
      endsAt,
    });
  }
  return windows.sort((a, b) => a.startsAt.getTime() - b.startsAt.getTime());
}

export interface HeadlineGroup {
  currency: string;
  worst: NewsItemView["severity"];
  items: NewsItemView[];
}

const SEVERITY_RANK = { normal: 0, elevated: 1, severe: 2 } as const;

/** Headlines under the currency that issued them ("General" when none), the loudest group first. */
export function groupHeadlines(items: NewsItemView[]): HeadlineGroup[] {
  const groups = new Map<string, HeadlineGroup>();
  for (const item of items) {
    const currency = item.currencies[0] ?? "General";
    const group = groups.get(currency) ?? { currency, worst: "normal", items: [] };
    group.items.push(item);
    if (SEVERITY_RANK[item.severity] > SEVERITY_RANK[group.worst]) group.worst = item.severity;
    groups.set(currency, group);
  }
  for (const g of groups.values()) {
    g.items.sort(
      (a, b) =>
        SEVERITY_RANK[b.severity] - SEVERITY_RANK[a.severity] ||
        Date.parse(b.published_at) - Date.parse(a.published_at),
    );
  }
  return [...groups.values()].sort(
    (a, b) =>
      SEVERITY_RANK[b.worst] - SEVERITY_RANK[a.worst] ||
      Number(a.currency === "General") - Number(b.currency === "General") ||
      a.currency.localeCompare(b.currency),
  );
}

export interface DayBucket {
  day: string;
  label: string;
  events: CalendarEventView[];
}

const WEEKDAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const DAY_MS = 86_400_000;

/** The next `days` UTC days starting today, empty days included, events in time order. */
export function weekAhead(events: CalendarEventView[], now: Date, days = 7): DayBucket[] {
  const start = Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate());
  const buckets: DayBucket[] = Array.from({ length: days }, (_, i) => {
    const d = new Date(start + i * DAY_MS);
    return {
      day: d.toISOString().slice(0, 10),
      label: i === 0 ? "Today" : `${WEEKDAYS[d.getUTCDay()]} ${d.getUTCDate()} ${MONTHS[d.getUTCMonth()]}`,
      events: [],
    };
  });
  for (const e of [...events].sort((a, b) => Date.parse(a.scheduled_at) - Date.parse(b.scheduled_at))) {
    const index = Math.floor((Date.parse(e.scheduled_at) - start) / DAY_MS);
    buckets[index]?.events.push(e);
  }
  return buckets;
}
