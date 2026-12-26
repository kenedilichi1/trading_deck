import { describe, expect, it } from "vitest";
import { describeBalance } from "@/utils/balance";

const base = { runBalance: null, planned: 100, brokerLoading: false };

describe("describeBalance", () => {
  it("prefers the broker, and names the planned balance when it differs", () => {
    const b = describeBalance({ ...base, broker: { balance: "200.00", equity: "205.00", mode: "demo" } });
    expect(b.source).toBe("broker");
    expect(b.amount).toBe(200);
    expect(b.differsFromPlan).toBe(true);
    expect(b.note).toBe("Your limits are worked out on a planned balance of $100.00. Change it under My money & risk.");
    expect(b.hint).toContain("Broker");
    expect(b.hint).toContain("equity $205.00");
  });

  it("has no note when broker and plan agree", () => {
    const b = describeBalance({ ...base, broker: { balance: "100.00", equity: null, mode: "demo" } });
    expect(b.differsFromPlan).toBe(false);
    expect(b.note).toBeNull();
  });

  it("falls back to the run on screen, then to the plan, and says so", () => {
    expect(describeBalance({ ...base, broker: null, runBalance: 10050 }).source).toBe("run");
    const planned = describeBalance({ ...base, broker: null });
    expect(planned.source).toBe("planned");
    expect(planned.hint).toContain("not connected");
  });

  it("says it is still checking while the broker has not answered", () => {
    const b = describeBalance({ ...base, broker: null, brokerLoading: true });
    expect(b.source).toBe("planned");
    expect(b.hint).toBe("Checking your broker…");
  });
});
