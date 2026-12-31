import { describe, expect, it } from "vitest";
import {
  buildMarketMapLines,
  buildMarketMapMarkers,
} from "@/features/crypto/utils/marketMapChart";
import * as fx from "@tests/support/fixtures";

describe("marketMapChart", () => {
  it("builds nearest S/R lines plus up to 4 strongest unique extra zones", () => {
    const mapWithManyZones = {
      ...fx.cryptoMarketMap,
      zones: [
        ...fx.cryptoMarketMap.zones,
        {
          kind: "support" as const,
          low: "59000.00",
          high: "59200.00",
          touches: 2,
          strength: 0.9,
          last_touch_index: 2,
          source: "swing",
        },
        {
          kind: "resistance" as const,
          low: "67000.00",
          high: "67200.00",
          touches: 4,
          strength: 0.8,
          last_touch_index: 8,
          source: "swing",
        },
        {
          kind: "support" as const,
          low: "58000.00",
          high: "58200.00",
          touches: 1,
          strength: 0.7,
          last_touch_index: 1,
          source: "swing",
        },
        {
          kind: "resistance" as const,
          low: "68000.00",
          high: "68200.00",
          touches: 1,
          strength: 0.5,
          last_touch_index: 3,
          source: "swing",
        },
        {
          kind: "support" as const,
          low: "57000.00",
          high: "57200.00",
          touches: 1,
          strength: 0.1,
          last_touch_index: 0,
          source: "swing",
        },
      ],
    };

    const lines = buildMarketMapLines(mapWithManyZones, 2);
    // 2 nearest (support + resistance) + 4 strongest extras = 6 max
    expect(lines).toHaveLength(6);
    expect(lines[0]).toMatchObject({ title: "Nearest S", price: "62650.00" });
    expect(lines[1]).toMatchObject({ title: "Nearest R", price: "65950.00" });
    // Weakest zone (57100.00, strength 0.1) is excluded
    expect(lines.some((l) => l.price === "57100.00")).toBe(false);
  });

  it("maps BOS/CHoCH breaks and swings into chart markers", () => {
    const markers = buildMarketMapMarkers(fx.cryptoMarketMap);
    expect(markers).toEqual(
      expect.arrayContaining([
        expect.objectContaining({ text: "BOS", shape: "arrowUp" }),
        expect.objectContaining({ text: "HL", shape: "circle", position: "belowBar" }),
        expect.objectContaining({ text: "HH", shape: "circle", position: "aboveBar" }),
      ]),
    );
  });
});
