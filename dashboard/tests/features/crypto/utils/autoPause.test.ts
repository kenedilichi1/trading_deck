import { describe, expect, it } from "vitest";
import {
  assumedLossText,
  canConfirmResume,
  drawdownText,
  expectancyText,
  holdText,
  NOT_EVALUATED_TEXT,
  pauseRuleText,
} from "@/features/crypto/utils/autoPause";
import { pauseRow } from "@tests/support/fixtures";

describe("autoPause utils", () => {
  it("states the rule in plain words from the API thresholds", () => {
    expect(pauseRuleText(10, 40)).toBe(
      "A strategy is paused if it falls 10R below its peak, or its average is still negative after 40 trades. A paused strategy can still close its open trade but opens no new ones.",
    );
  });

  it("shows the drawdown against the limit", () => {
    // The row's max_drawdown_r is its deepest fall so far; the limit comes from the rule.
    expect(drawdownText(pauseRow({ drawdown_r: 3.2, max_drawdown_r: 4.5 }), 10)).toBe("3.2R of 10R");
  });

  it("shows expectancy with how many trades are still needed", () => {
    expect(expectancyText(pauseRow({ expectancy_r: 0.125, trades_since_resume: 12 }), 40)).toBe(
      "+0.13R (needs 40 trades, 28 to go)",
    );
    expect(expectancyText(pauseRow({ expectancy_r: -0.3, trades_since_resume: 40 }), 40)).toBe(
      "-0.30R",
    );
  });

  it("says the history is incomplete instead of showing numbers", () => {
    expect(NOT_EVALUATED_TEXT).toBe("not evaluated: trade history incomplete");
  });

  it("needs the exact word and a reason to confirm", () => {
    expect(canConfirmResume("RESUME", "checked the fills")).toBe(true);
    expect(canConfirmResume("resume", "x")).toBe(false);
    expect(canConfirmResume("RESUME", "   ")).toBe(false);
  });
});

describe("data hold and assumed losses", () => {
  it("describes a data hold with its start, bar count and that it lifts by itself", () => {
    const text = holdText(
      pauseRow({ data_hold: true, unjudged_since: "2027-01-01T08:00:00Z", failed_checks: 1 }),
    );
    expect(text).toMatch(/^trade history unavailable since .+ · 1 bar unjudged · lifts by itself/);
  });

  it("mentions unpriced trades counted as losses only when there are some", () => {
    expect(assumedLossText(pauseRow({ assumed_loss_trades: 3 }))).toBe(
      "incl. 3 unpriced counted as \u22121R",
    );
    expect(assumedLossText(pauseRow({ assumed_loss_trades: 0 }))).toBe("");
    expect(assumedLossText(pauseRow({ assumed_loss_trades: null }))).toBe("");
  });
});
