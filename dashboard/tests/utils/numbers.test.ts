import { describe, expect, it } from "vitest";
import { pipsBetween, pipSize, relativeTime, splitPrice } from "@/utils/numbers";

describe("pipSize", () => {
  it("is 0.0001 for most pairs and 0.01 for yen pairs", () => {
    expect(pipSize("EURUSD")).toBe(0.0001);
    expect(pipSize("EUR/USD")).toBe(0.0001);
    expect(pipSize("USDJPY")).toBe(0.01);
    expect(pipSize("GBPJPY")).toBe(0.01);
  });
});

describe("splitPrice", () => {
  it("keeps the pip digits big and the fractional pip small", () => {
    expect(splitPrice("1.10234", 5, "EURUSD")).toEqual({
      head: "1.1023",
      pipette: "4",
    });
    expect(splitPrice(151.234, 3, "USDJPY")).toEqual({
      head: "151.23",
      pipette: "4",
    });
  });

  it("has no small digit when the price has no fractional pip", () => {
    expect(splitPrice("1.1023", 4, "EURUSD")).toEqual({
      head: "1.1023",
      pipette: "",
    });
  });

  it("pads to the precision so trailing zeros stay visible", () => {
    expect(splitPrice("1.1", 5, "EURUSD")).toEqual({
      head: "1.1000",
      pipette: "0",
    });
  });
});

describe("pipsBetween", () => {
  it("is signed and measured in pips", () => {
    expect(pipsBetween(1.1, 1.1025, "EURUSD")).toBeCloseTo(25, 6);
    expect(pipsBetween(151.5, 151.0, "USDJPY")).toBeCloseTo(-50, 6);
  });
});

describe("relativeTime", () => {
  const now = new Date("2026-12-26T10:00:00Z");
  it("describes the past", () => {
    expect(relativeTime("2026-12-26T09:59:40Z", now)).toBe("just now");
    expect(relativeTime("2026-12-26T09:45:00Z", now)).toBe("15 min ago");
    expect(relativeTime("2026-12-26T07:00:00Z", now)).toBe("3 h ago");
    expect(relativeTime("2026-12-23T10:00:00Z", now)).toBe("3 d ago");
  });
  it("describes the future as a countdown", () => {
    expect(relativeTime("2026-12-26T10:30:00Z", now)).toBe("in 30 min");
    expect(relativeTime("2026-12-26T12:10:00Z", now)).toBe("in 2 h 10 min");
    expect(relativeTime("2026-12-28T10:00:00Z", now)).toBe("in 2 d");
  });
});
