import { describe, expect, it } from "vitest";
import type { CalendarEventView, IntelligenceSummaryResponse, NewsItemView } from "@/types/api";
import { blackoutWindows, currencyShocks, groupHeadlines, weekAhead } from "@/features/news/utils/newsNow";

const shock = (currency: string, level: "none" | "elevated" | "severe", reasons: string[] = []) => ({
  currency,
  level,
  reasons,
  evaluated_at: "2026-12-26T09:00:00Z",
});

function summary(symbol: string, base: ReturnType<typeof shock>, quote: ReturnType<typeof shock>, bb = false, qb = false): IntelligenceSummaryResponse {
  return {
    symbol,
    as_of: "2026-12-26T09:00:00Z",
    counts: {},
    snapshot: {
      base_shock: base,
      quote_shock: quote,
      base_blackout: bb,
      quote_blackout: qb,
      rate_diff_pct: null,
      rate_score: 0,
      calendar_score: 0,
      news_score: 0,
      positioning_score: 0,
      risk_mood_score: 0,
      headline_count: 0,
    },
    recent_alerts: [],
  };
}

describe("currencyShocks", () => {
  it("lists every currency of every pair once, worst first", () => {
    const list = currencyShocks([
      summary("EURUSD", shock("EUR", "none"), shock("USD", "elevated", ["FOMC statement"])),
      summary("GBPUSD", shock("GBP", "none"), shock("USD", "elevated", ["FOMC statement"])),
      summary("USDJPY", shock("USD", "elevated", ["FOMC statement"]), shock("JPY", "severe", ["BoJ surprise"])),
    ]);
    expect(list.map((c) => c.currency)).toEqual(["JPY", "USD", "EUR", "GBP"]);
    expect(list.find((c) => c.currency === "USD")?.reasons).toEqual(["FOMC statement"]);
  });

  it("keeps the worst level and any blackout when pairs disagree", () => {
    const list = currencyShocks([
      summary("EURUSD", shock("EUR", "none"), shock("USD", "none"), false, true),
      summary("USDJPY", shock("USD", "severe", ["x"]), shock("JPY", "none")),
    ]);
    const usd = list.find((c) => c.currency === "USD");
    expect(usd?.level).toBe("severe");
    expect(usd?.inBlackout).toBe(true);
  });
});

const ev = (o: Partial<CalendarEventView>): CalendarEventView => ({
  event_id: "e",
  source: "s",
  currency: "USD",
  title: "Non-Farm Payrolls",
  impact: "high",
  scheduled_at: "2026-12-26T12:00:00Z",
  actual: null,
  forecast: null,
  previous: null,
  unit: "",
  in_blackout: false,
  ...o,
});

describe("blackoutWindows", () => {
  const rule = { impact: "medium" as const, minutesBefore: 30, minutesAfter: 30 };
  const now = new Date("2026-12-26T11:45:00Z");

  it("marks an event inside its window as active and one ahead as upcoming", () => {
    const w = blackoutWindows(
      [ev({ event_id: "a" }), ev({ event_id: "b", currency: "EUR", scheduled_at: "2026-12-26T15:00:00Z" })],
      now,
      rule,
    );
    expect(w.map((x) => [x.event.event_id, x.state])).toEqual([
      ["a", "active"],
      ["b", "upcoming"],
    ]);
    expect(w[0]?.endsAt.toISOString()).toBe("2026-12-26T12:30:00.000Z");
    expect(w[1]?.startsAt.toISOString()).toBe("2026-12-26T14:30:00.000Z");
  });

  it("ignores events below the configured impact and windows already over", () => {
    const w = blackoutWindows(
      [ev({ impact: "low" }), ev({ event_id: "old", scheduled_at: "2026-12-26T09:00:00Z" })],
      now,
      rule,
    );
    expect(w).toEqual([]);
  });

  it("with a high-only rule skips medium events", () => {
    expect(blackoutWindows([ev({ impact: "medium" })], now, { ...rule, impact: "high" })).toEqual([]);
  });
});

const item = (o: Partial<NewsItemView>): NewsItemView => ({
  item_id: "i",
  source: "fed_rss",
  published_at: "2026-12-24T07:00:00Z",
  fetched_at: "2026-12-24T07:00:00Z",
  title: "t",
  summary: "",
  url: "",
  currencies: ["USD"],
  event_tags: [],
  tone_score: 0,
  severity: "normal",
  ...o,
});

describe("groupHeadlines", () => {
  it("groups by issuer currency, worst severity group first, severe items first inside", () => {
    const groups = groupHeadlines([
      item({ item_id: "1", currencies: ["EUR"], severity: "normal" }),
      item({ item_id: "2", currencies: ["USD"], severity: "normal", published_at: "2026-12-25T00:00:00Z" }),
      item({ item_id: "3", currencies: ["USD"], severity: "elevated", published_at: "2026-12-20T00:00:00Z" }),
      item({ item_id: "4", currencies: [], severity: "normal" }),
    ]);
    expect(groups.map((g) => g.currency)).toEqual(["USD", "EUR", "General"]);
    expect(groups[0]?.worst).toBe("elevated");
    expect(groups[0]?.items.map((i) => i.item_id)).toEqual(["3", "2"]);
  });
});

describe("weekAhead", () => {
  it("gives seven days from today, empty days included, events in time order", () => {
    const days = weekAhead(
      [
        ev({ event_id: "late", scheduled_at: "2026-12-28T15:00:00Z" }),
        ev({ event_id: "early", scheduled_at: "2026-12-28T08:00:00Z" }),
        ev({ event_id: "outside", scheduled_at: "2027-01-20T08:00:00Z" }),
        ev({ event_id: "past", scheduled_at: "2026-12-25T08:00:00Z" }),
      ],
      new Date("2026-12-26T10:00:00Z"),
    );
    expect(days).toHaveLength(7);
    expect(days[0]?.day).toBe("2026-12-26");
    expect(days[0]?.label).toBe("Today");
    expect(days[2]?.events.map((e) => e.event_id)).toEqual(["early", "late"]);
    expect(days.flatMap((d) => d.events.map((e) => e.event_id))).not.toContain("outside");
    expect(days.flatMap((d) => d.events.map((e) => e.event_id))).not.toContain("past");
  });
});
