import { describe, expect, it } from "vitest";
import {
  confidenceLabel,
  curveSkipSummary,
  exitReasonLabel,
  fmtR,
  fmtUsd,
  gapSentences,
  laneReasonLabel,
  pctLabel,
  rColor,
} from "@/features/crypto/utils/scorecard";

describe("laneReasonLabel", () => {
  it("turns the snake_case after 'no signal:' into plain words", () => {
    expect(laneReasonLabel("no signal: adx_below_threshold")).toBe("No signal: adx below threshold");
  });
  it("keeps other reasons readable", () => {
    expect(laneReasonLabel("rejected: fee_gate")).toBe("Rejected: fee gate");
    expect(laneReasonLabel("held by crypto_trend_4h")).toBe("Held by crypto trend 4h");
  });
  it("shows a dash when there is no reason", () => {
    expect(laneReasonLabel(null)).toBe("—");
    expect(laneReasonLabel(undefined)).toBe("—");
  });
});

describe("number labels", () => {
  it("formats R with a sign and dashes for null", () => {
    expect(fmtR(0.321)).toBe("+0.32R");
    expect(fmtR(-1)).toBe("-1.00R");
    expect(fmtR(null)).toBe("—");
  });
  it("formats percents and dollars", () => {
    expect(pctLabel(0.5)).toBe("50%");
    expect(pctLabel(null)).toBe("—");
    expect(fmtUsd(20.4)).toBe("$20.40");
  });
  it("colours R by sign", () => {
    expect(rColor(0.3)).toBe("teal");
    expect(rColor(-0.3)).toBe("red");
    expect(rColor(0)).toBeUndefined();
    expect(rColor(null)).toBeUndefined();
  });
});

describe("confidenceLabel", () => {
  it("says how many more trades are needed", () => {
    expect(confidenceLabel(0.83, 28)).toBe("83% (needs ~28 more trades)");
  });
  it("shows just the percentage when enough trades", () => {
    expect(confidenceLabel(0.97, 0)).toBe("97%");
    expect(confidenceLabel(0.97, null)).toBe("97%");
  });
  it("says not enough trades when PSR is null", () => {
    expect(confidenceLabel(null, null)).toBe("not enough trades yet");
  });
});

describe("exitReasonLabel", () => {
  it("makes exit reasons readable", () => {
    expect(exitReasonLabel("strategy_exit")).toBe("strategy exit");
  });
});

describe("gapSentences", () => {
  it("is empty when nothing is missing or estimated", () => {
    expect(gapSentences({ unpriced: 0, unresolved: 0, estimated: 0 })).toEqual([]);
  });

  it("uses singular and plural wording", () => {
    expect(gapSentences({ unpriced: 2, unresolved: 1, estimated: 1 })).toEqual([
      "2 trades have no price and are left out of the numbers.",
      "1 trade could not be rebuilt.",
      "1 trade is estimated from the journal (no exchange record).",
    ]);
  });
});

describe("curveSkipSummary", () => {
  const none = {
    unplaceable: 0,
    fee_gate: 0,
    unpriced: 0,
    after_daily_stop: 0,
    after_weekly_stop: 0,
    after_drawdown_stop: 0,
  };

  it("says when nothing was skipped", () => {
    expect(curveSkipSummary(1, 0, none, "$20")).toBe("Took 1 trade. Skipped none.");
  });

  it("lists only the reasons that skipped trades, in order", () => {
    expect(
      curveSkipSummary(5, 3, { ...none, after_weekly_stop: 1, unplaceable: 2 }, "$20"),
    ).toBe("Took 5 trades. Skipped 3: 2 not placeable at $20, 1 after the weekly loss stop.");
  });
});
