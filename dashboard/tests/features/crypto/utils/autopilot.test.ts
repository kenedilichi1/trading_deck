import { describe, expect, it } from "vitest";
import {
  autopilotStateView,
  countdownLabel,
  groupLanes,
} from "@/features/crypto/utils/autopilot";
import * as fx from "@tests/support/fixtures";

const NOW = new Date("2024-01-05T03:55:00Z");

describe("countdownLabel", () => {
  it("shows hours, minutes and seconds to the next run", () => {
    expect(countdownLabel("2024-01-05T05:00:15Z", NOW)).toBe("1h 05m 15s");
  });
  it("drops the hours when under one hour", () => {
    expect(countdownLabel("2024-01-05T04:00:15Z", NOW)).toBe("5m 15s");
  });
  it("shows seconds only when under a minute", () => {
    expect(countdownLabel("2024-01-05T03:55:09Z", NOW)).toBe("9s");
  });
  it("says due now when the time has passed", () => {
    expect(countdownLabel("2024-01-05T03:00:00Z", NOW)).toBe("due now");
  });
  it("shows a dash with no next run", () => {
    expect(countdownLabel(null, NOW)).toBe("—");
    expect(countdownLabel(undefined, NOW)).toBe("—");
  });
});

describe("groupLanes", () => {
  it("splits lanes into Testnet and Spot Paper", () => {
    const groups = groupLanes(fx.cryptoAutopilotRunning.lanes);
    expect(groups.map((g) => g.title)).toEqual(["Testnet", "Spot Paper"]);
    expect(groups[0]?.lanes.map((l) => l.lane.symbol)).toEqual(["BTCUSDT"]);
    expect(groups[1]?.lanes.map((l) => l.lane.symbol)).toEqual(["BTCUSDT_SPOT"]);
  });
  it("omits empty groups", () => {
    expect(groupLanes([])).toEqual([]);
  });
});

describe("autopilotStateView", () => {
  it("labels each state", () => {
    expect(autopilotStateView("running").label).toBe("Running");
    expect(autopilotStateView("halted").label).toBe("Halted");
    expect(autopilotStateView("stopped").label).toBe("Stopped");
    expect(autopilotStateView("starting").label).toBe("Starting");
  });
});
