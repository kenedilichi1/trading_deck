import { describe, expect, it } from "vitest";
import { runWords } from "@/utils/mode";

describe("runWords", () => {
  it("calls a replay a practice run on demo", () => {
    expect(runWords("demo").title).toBe("Practice run");
  });
  it("calls it a simulation when Live or unknown, with no demo or practice wording", () => {
    for (const mode of ["live", "unknown", null] as const) {
      const w = runWords(mode);
      expect(w.title).toBe("Simulation");
      expect(JSON.stringify(w)).not.toMatch(/practi[sc]|demo|fake money/i);
    }
  });
});
