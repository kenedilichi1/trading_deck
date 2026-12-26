import { describe, expect, it } from "vitest";
import { sessionBands, sessionOf } from "@/lib/sessions";

describe("sessionOf (UTC hours)", () => {
  it("labels the forex sessions", () => {
    expect(sessionOf("2026-12-22T03:00:00Z")).toBe("asia");
    expect(sessionOf("2026-12-22T23:00:00Z")).toBe("asia");
    expect(sessionOf("2026-12-22T09:00:00Z")).toBe("london");
    expect(sessionOf("2026-12-22T13:00:00Z")).toBe("overlap");
    expect(sessionOf("2026-12-22T18:00:00Z")).toBe("newyork");
    expect(sessionOf("2026-12-22T21:30:00Z")).toBe("quiet");
  });
});

describe("sessionBands", () => {
  const bars = [
    { time: "2026-12-22T03:00:00Z" },
    { time: "2026-12-22T09:00:00Z" },
    { time: "2026-12-22T21:30:00Z" },
  ];

  it("gives one coloured column per bar and skips the quiet hours", () => {
    const bands = sessionBands(bars, "H1");
    expect(bands).toHaveLength(3);
    expect(bands[0]?.color).not.toBe(bands[1]?.color);
    expect(bands[2]?.color).toBe("transparent");
    expect(bands.every((b) => b.value === 1)).toBe(true);
  });

  it("does not shade daily or longer charts, where a session is smaller than a bar", () => {
    expect(sessionBands(bars, "D1")).toEqual([]);
    expect(sessionBands(bars, "H4")).toEqual([]);
  });
});

import { mergeRuns } from "@/lib/sessions";

describe("mergeRuns (one shape per stretch of the same session)", () => {
  it("joins neighbouring bars of the same colour and skips transparent ones", () => {
    const runs = mergeRuns(
      [
        { time: "2026-12-22T07:00:00Z", value: 1, color: "a" },
        { time: "2026-12-22T08:00:00Z", value: 1, color: "a" },
        { time: "2026-12-22T09:00:00Z", value: 1, color: "b" },
        { time: "2026-12-22T21:30:00Z", value: 1, color: "transparent" },
      ],
      "H1",
    );
    expect(runs).toEqual([
      { from: "2026-12-22T07:00:00Z", to: "2026-12-22T08:00:00Z", color: "a" },
      { from: "2026-12-22T09:00:00Z", to: "2026-12-22T09:00:00Z", color: "b" },
    ]);
  });

  it("breaks a run at a gap such as the weekend", () => {
    const runs = mergeRuns(
      [
        { time: "2026-12-18T20:00:00Z", value: 1, color: "a" },
        { time: "2026-12-21T01:00:00Z", value: 1, color: "a" },
      ],
      "H1",
    );
    expect(runs).toHaveLength(2);
  });
});
