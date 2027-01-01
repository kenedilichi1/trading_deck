import { describe, expect, it } from "vitest";
import { dsrColor, dsrText, pboText } from "@/features/research/utils/honesty";

describe("dsrColor", () => {
  it("is teal from 95%, red under 50%, neutral between, neutral when unknown", () => {
    expect(dsrColor(0.95)).toBe("teal");
    expect(dsrColor(0.97)).toBe("teal");
    expect(dsrColor(0.49)).toBe("red");
    expect(dsrColor(0.5)).toBe("neutral");
    expect(dsrColor(0.9)).toBe("neutral");
    expect(dsrColor(null)).toBe("neutral");
  });
});

describe("dsrText", () => {
  it("shows a whole percent, or says there are not enough trials", () => {
    expect(dsrText(0.38)).toBe("38%");
    expect(dsrText(null)).toBe("not enough trials yet");
  });
});

describe("pboText", () => {
  it("shows the percent and variants, else the note, else a dash", () => {
    expect(pboText(0.45, 14, null)).toBe("45% across 14 variants");
    expect(pboText(null, null, "Needs at least 4 variants.")).toBe("Needs at least 4 variants.");
    expect(pboText(null, null, null)).toBe("—");
  });
});
