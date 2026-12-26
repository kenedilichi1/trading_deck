import { describe, expect, it } from "vitest";
import type { CalendarEventView, NewsItemView } from "@/types/api";
import { chartEvents, eventMarkers } from "@/utils/chartEvents";

const bars = [
  { time: "2026-12-22T10:00:00Z" },
  { time: "2026-12-22T11:00:00Z" },
  { time: "2026-12-22T12:00:00Z" },
];

const cal = (o: Partial<CalendarEventView>): CalendarEventView => ({
  event_id: "c1",
  source: "official_schedule",
  currency: "USD",
  title: "Non-Farm Payrolls",
  impact: "high",
  scheduled_at: "2026-12-22T11:30:00Z",
  actual: null,
  forecast: null,
  previous: null,
  unit: "K",
  in_blackout: false,
  ...o,
});

const news = (o: Partial<NewsItemView>): NewsItemView => ({
  item_id: "n1",
  source: "ecb_rss",
  published_at: "2026-12-22T10:20:00Z",
  fetched_at: "2026-12-22T10:21:00Z",
  title: "ECB holds rates",
  summary: "",
  url: "",
  currencies: ["EUR"],
  event_tags: ["central_bank"],
  tone_score: 0,
  severity: "elevated",
  ...o,
});

describe("eventMarkers", () => {
  it("puts a high-impact event on the bar it falls in, coloured as severe", () => {
    const m = eventMarkers(
      { calendar: [cal({})], news: [] },
      "EURUSD",
      bars,
      "H1",
    );
    expect(m).toHaveLength(1);
    expect(m[0]?.time).toBe("2026-12-22T11:00:00Z");
    expect(m[0]?.text).toBe("!! USD");
    expect(m[0]?.color).toBe("#e03131");
  });

  it("colours medium impact and elevated news as a warning, and skips normal news", () => {
    const m = eventMarkers(
      {
        calendar: [cal({ impact: "medium", event_id: "c2" })],
        news: [news({}), news({ item_id: "n2", severity: "normal" })],
      },
      "EURUSD",
      bars,
      "H1",
    );
    expect(m).toHaveLength(2);
    expect(m.every((x) => x.color === "#f59f00")).toBe(true);
  });

  it("only shows events for the two currencies of the pair", () => {
    const m = eventMarkers(
      {
        calendar: [cal({ currency: "JPY" })],
        news: [news({ currencies: ["GBP"] })],
      },
      "EURUSD",
      bars,
      "H1",
    );
    expect(m).toEqual([]);
  });

  it("leaves out events outside the bars on the chart", () => {
    const m = eventMarkers(
      {
        calendar: [
          cal({ scheduled_at: "2026-12-30T11:30:00Z" }),
          cal({ event_id: "c3", scheduled_at: "2026-12-01T11:30:00Z" }),
        ],
        news: [],
      },
      "EURUSD",
      bars,
      "H1",
    );
    expect(m).toEqual([]);
  });

  it("marks severe news with a double exclamation so it reads without colour", () => {
    const m = eventMarkers(
      { calendar: [], news: [news({ severity: "severe" })] },
      "EURUSD",
      bars,
      "H1",
    );
    expect(m[0]?.text).toBe("!! EUR");
    expect(m[0]?.color).toBe("#e03131");
  });
});

describe("chartEvents (the full list shown under the chart)", () => {
  it("keeps the headline and time that the short chart mark leaves out, newest first", () => {
    const list = chartEvents(
      { calendar: [cal({})], news: [news({ severity: "severe", published_at: "2026-12-22T10:20:00Z" })] },
      "EURUSD",
      bars,
      "H1",
    );
    expect(list.map((e) => e.title)).toEqual(["Non-Farm Payrolls", "ECB holds rates"]);
    expect(list[0]).toMatchObject({ currency: "USD", severity: "severe", time: "2026-12-22T11:30:00Z" });
  });
});
