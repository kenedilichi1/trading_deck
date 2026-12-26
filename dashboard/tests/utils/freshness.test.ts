import { describe, expect, it } from "vitest";
import { describeFetchAge, describeFreshness, describeStoredHistory } from "@/utils/freshness";

const at = (iso: string) => new Date(iso);

describe("describeFreshness (live bars)", () => {
  it("is fresh when the last bar is the current one", () => {
    const f = describeFreshness("2026-12-22T10:15:00Z", at("2026-12-22T10:20:00Z"), "M15");
    expect(f.level).toBe("fresh");
    expect(f.text).toBe("Last bar 22 Dec 10:15 UTC");
  });

  it("says the market is closed at the weekend and how old the last bar is", () => {
    // A Saturday: the last bar is Thursday evening's.
    const f = describeFreshness("2026-12-24T20:45:00Z", at("2026-12-26T08:29:00Z"), "M15");
    expect(f.level).toBe("closed");
    expect(f.text).toContain("Market closed");
    expect(f.text).toContain("24 Dec 20:45 UTC");
    expect(f.text).toContain("35 h ago");
  });

  it("is stale on a weekday when no newer bar has come", () => {
    const f = describeFreshness("2026-12-21T09:00:00Z", at("2026-12-22T10:20:00Z"), "M15");
    expect(f.level).toBe("stale");
    expect(f.text).toContain("21 Dec 09:00 UTC");
    expect(f.text).toContain("25 h ago");
    expect(f.text).toContain("no newer bars");
  });

  it("treats the FX week as closed from Friday 22:00 to Sunday 22:00 UTC", () => {
    const last = "2026-12-18T21:45:00Z";
    const level = (now: string) => describeFreshness(last, at(now), "M15").level;
    expect(level("2026-12-18T21:59:00Z")).toBe("fresh"); // still Friday trading
    expect(level("2026-12-18T22:00:00Z")).toBe("closed");
    expect(level("2026-12-20T21:59:00Z")).toBe("closed");
    expect(level("2026-12-20T22:00:00Z")).toBe("stale"); // reopened, but no bar yet
  });

  it("allows a daily bar a full day and a bit before calling it stale", () => {
    const f = describeFreshness("2026-12-21T22:00:00Z", at("2026-12-22T22:30:00Z"), "D1");
    expect(f.level).toBe("fresh");
  });

  it("has nothing to say about an empty chart", () => {
    expect(describeFreshness(null, at("2026-12-22T10:20:00Z"), "M15").level).toBe("none");
  });
});

describe("describeStoredHistory (stored bars)", () => {
  it("warns when the stored history ended long ago", () => {
    const f = describeStoredHistory("2025-12-31T21:57:00Z", at("2026-12-26T08:29:00Z"));
    expect(f.level).toBe("stale");
    expect(f.text).toContain("Stored history ends 31 Dec 2025");
    expect(f.text).toContain("359 days ago");
    expect(f.text).toContain("not the current price");
  });

  it("is fine when the stored history is recent", () => {
    const f = describeStoredHistory("2026-12-24T21:57:00Z", at("2026-12-26T08:29:00Z"));
    expect(f.level).toBe("fresh");
  });

  it("has nothing to say when nothing is stored", () => {
    expect(describeStoredHistory(null, at("2026-12-26T08:29:00Z")).level).toBe("none");
  });
});

describe("describeFetchAge (a figure the dashboard polls for)", () => {
  const now = at("2026-12-22T10:00:00Z");
  it("is fresh when it was fetched within the allowed age", () => {
    const f = describeFetchAge("2026-12-22T09:59:40Z", now, 90_000, "Balance");
    expect(f.level).toBe("fresh");
    expect(f.text).toBe("Balance updated 20 s ago");
  });
  it("is stale, and says so in words, when polling has stopped getting through", () => {
    const f = describeFetchAge("2026-12-22T09:50:00Z", now, 90_000, "Balance");
    expect(f.level).toBe("stale");
    expect(f.text).toContain("10 min ago");
    expect(f.text).toContain("could not be refreshed");
  });
  it("has no state before the first answer", () => {
    expect(describeFetchAge(null, now, 90_000, "Balance").level).toBe("none");
  });
});
