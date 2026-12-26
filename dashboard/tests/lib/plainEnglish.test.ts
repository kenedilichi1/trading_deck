import { describe, expect, it } from "vitest";
import {
  describeTrade,
  pairLabel,
  plainJobError,
  plainReason,
  reportIdFromPath,
  spanWords,
  strategyMeta,
  timeframeWords,
} from "@/lib/plainEnglish";

describe("plainEnglish", () => {
  it("translates strategy names, pairs, and timeframes", () => {
    expect(strategyMeta("london_breakout").title).toBe("London Breakout");
    expect(strategyMeta("london_breakout").recommended).toBe(true);
    expect(pairLabel("EURUSD")).toBe("EUR/USD");
    expect(timeframeWords("M15")).toBe("checks every 15 minutes");
    expect(timeframeWords("D1")).toBe("checks once a day");
  });

  it("formats trade results and reasons in plain words", () => {
    const sentence = describeTrade({
      position_id: "p1",
      decision_id: "d1",
      symbol: "EURUSD",
      side: "buy",
      units: 1000,
      entry_time: "2024-01-02T09:15:00Z",
      entry_price: "1.1000",
      stop_price: "1.0990",
      exit_time: "2024-01-02T12:00:00Z",
      exit_price: "1.0990",
      exit_reason: "stop_loss",
      commission: "0.10",
      pnl: "-1.00",
      currency: "USD",
    });
    expect(sentence).toContain("Bought EUR/USD");
    expect(sentence).toContain("stopped out");
    expect(sentence).toContain("$1.00 loss");

    expect(plainReason("daily loss limit reached")).toContain("today's loss limit");
    expect(plainReason("leverage cap not set")).toContain("turned off");
  });

  it("formats time spans in human words", () => {
    expect(spanWords("2024-01-01T00:00:00Z", "2024-04-01T00:00:00Z")).toBe("3 months");
    expect(spanWords("2024-01-01T00:00:00Z", "2024-01-04T00:00:00Z")).toBe("3 days");
  });

  it("translates legacy missing-bars job errors and extracts report IDs", () => {
    const err = plainJobError(
      "bollinger_reversion EURUSD: no EURUSD H1 bars in the range asked for; fetch them first: Run → Fetch data in the dashboard",
    );
    expect(err.message).toBe("No saved EUR/USD price data was found for those dates.");
    expect(err.actionTo).toBe("/data");
    expect(reportIdFromPath("reports/backtests/bollinger_reversion-EURUSD-20261220T111412Z.json")).toBe(
      "bollinger_reversion-EURUSD-20261220T111412Z",
    );
  });
});

import { plainDate, plainRunLabel } from "@/lib/plainEnglish";

describe("plainDate and plainRunLabel", () => {
  it("writes a date the way people say it", () => {
    expect(plainDate("2024-01-01")).toBe("1 Jan 2024");
    expect(plainDate("not a date")).toBe("not a date");
  });
  it("turns a replay label into a strategy name and pair", () => {
    expect(plainRunLabel("replay-ema_crossover-EURUSD")).toBe("Moving Average Cross · EUR/USD");
    expect(plainRunLabel("desk")).toBe("The live desk");
    expect(plainRunLabel("my own thing")).toBe("my own thing");
  });
});

import { plainBlockReason } from "@/lib/plainEnglish";

describe("plainBlockReason", () => {
  it("turns a filter name into words", () => {
    expect(plainBlockReason("adx_regime")).toBe("Blocked by the adx regime filter");
  });
});
