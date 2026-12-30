import { describe, expect, it } from "vitest";
import { activitySentence } from "@/features/home/utils/activity";
import type { Job } from "@/types/api";
import * as fx from "@tests/support/fixtures";

function makeStepJob(overrides: Partial<Job> = {}): Job {
  return {
    id: "job-step-act-1",
    kind: "crypto_run_step",
    params: {
      spec: "crypto/crypto_trend_4h.yaml",
      symbol: "BTCUSDT",
      execution_mode: "dry_run",
      bars_source: "live",
    },
    status: "done",
    progress: 1,
    log: [],
    result: fx.cryptoRunStepDryRunResult,
    error: null,
    cancel_requested: false,
    created_at: "2024-01-05T00:00:00Z",
    started_at: "2024-01-05T00:00:01Z",
    finished_at: "2024-01-05T00:00:02Z",
    ...overrides,
  };
}

describe("activitySentence for crypto_run_step", () => {
  it("formats completed crypto_run_step jobs without undefined", () => {
    const doneDry = activitySentence(makeStepJob(), "demo");
    expect(doneDry).toContain("BTCUSDT");
    expect(doneDry).toContain("dry run");
    expect(doneDry).not.toContain("undefined");

    const doneFilled = activitySentence(
      makeStepJob({ result: fx.cryptoRunStepFilledResult }),
      "demo",
    );
    expect(doneFilled).toContain("filled");
    expect(doneFilled).toContain("BUY 0.025");

    const halted = activitySentence(
      makeStepJob({
        result: {
          ...fx.cryptoRunStepDryRunResult,
          halted: true,
          halt_reason: "kill switch",
          signal_found: false,
          signal_side: null,
          outcome: null,
          qty: "0",
        },
      }),
      "demo",
    );
    expect(halted).toContain("halted");
    expect(halted).toContain("kill switch");

    const emergencyClosed = activitySentence(
      makeStepJob({
        result: {
          ...fx.cryptoRunStepFilledResult,
          halted: true,
          halt_reason: "kill_switch_triggered",
          outcome: "emergency_closed",
          kill_switch_triggered: true,
        },
      }),
      "demo",
    );
    expect(emergencyClosed).toContain("emergency closed");
    expect(emergencyClosed).toContain("BTCUSDT");
  });

  it("formats running and failed crypto_run_step jobs with human-readable job name", () => {
    const running = activitySentence(
      makeStepJob({ status: "running", result: null }),
      "demo",
    );
    expect(running).toBe("Crypto cycle is running…");

    const failed = activitySentence(
      makeStepJob({ status: "failed", result: null, error: "boom" }),
      "demo",
    );
    expect(failed).toBe("Crypto cycle stopped with an error");
  });
});
