import { describe, expect, it } from "vitest";
import {
  SHADOW_EMPTY_TEXT,
  SHADOW_LEGEND,
  shadowNetLabel,
  shadowRColor,
  shadowReasonColor,
} from "@/features/crypto/utils/shadow";

describe("shadow utils", () => {
  it("judges the auto-pause rule like other rules, not as a safety stop", () => {
    expect(shadowReasonColor("paused", -1.2)).toBe("teal");
    expect(shadowReasonColor("paused", 0.8)).toBe("red");
  });

  it("colours by the owner's outcome: negative R saved money (teal), positive cost money (red)", () => {
    expect(shadowRColor(-1.5)).toBe("teal");
    expect(shadowRColor(0.8)).toBe("red");
    expect(shadowRColor(0)).toBeUndefined();
    expect(shadowRColor(null)).toBeUndefined();
  });

  it("labels a signal's net R, or 'waiting for bars' while pending", () => {
    expect(shadowNetLabel("resolved", -1.5)).toBe("-1.50R");
    expect(shadowNetLabel("pending", null)).toBe("waiting for bars");
  });

  it("has plain legend and empty texts", () => {
    expect(SHADOW_LEGEND).toBe(
      "Negative R here means the blocked trade would have lost — the rule saved you money.",
    );
    expect(SHADOW_EMPTY_TEXT).toBe(
      "No blocked signals yet. Signals the rules stop will appear here and be scored as the market moves.",
    );
  });
});
