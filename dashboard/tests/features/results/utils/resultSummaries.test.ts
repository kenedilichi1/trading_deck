import { describe, expect, it } from "vitest";
import { jobSummaryText } from "@/features/results/utils/resultSummaries";
import type { Job } from "@/types/api";
import * as fx from "@tests/support/fixtures";

function makeCryptoRunStepJob(
  overrides: Partial<Job> = {},
): Job {
  return {
    id: "job-step-1",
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

describe("jobSummaryText for crypto_run_step", () => {
  it("formats a dry_run cycle summary with strategy, symbol, mode and outcome", () => {
    const summary = jobSummaryText(makeCryptoRunStepJob());
    expect(summary).not.toBeNull();
    expect(summary).toContain("crypto_trend_4h");
    expect(summary).toContain("BTCUSDT");
    expect(summary).toContain("dry-run");
    expect(summary).toContain("BUY");
    expect(summary).toContain("0.025");
    expect(summary).not.toContain("undefined");
  });

  it("formats halted, warming up, and no-signal crypto_run_step results", () => {
    const halted = jobSummaryText(
      makeCryptoRunStepJob({
        result: {
          ...fx.cryptoRunStepDryRunResult,
          halted: true,
          halt_reason: "crypto kill switch engaged",
          signal_found: false,
          signal_side: null,
          outcome: null,
          qty: "0",
        },
      }),
    );
    expect(halted).toContain("halted");
    expect(halted).toContain("crypto kill switch engaged");

    const warming = jobSummaryText(
      makeCryptoRunStepJob({
        result: {
          ...fx.cryptoRunStepDryRunResult,
          warming_up: true,
          bars_evaluated: 40,
          signal_found: false,
          signal_side: null,
          outcome: null,
          qty: "0",
        },
      }),
    );
    expect(warming).toContain("warming up");
    expect(warming).toContain("40 bars");

    const noSignal = jobSummaryText(
      makeCryptoRunStepJob({
        result: {
          ...fx.cryptoRunStepDryRunResult,
          signal_found: false,
          signal_side: null,
          outcome: null,
          qty: "0",
        },
      }),
    );
    expect(noSignal).toContain("no signal");

    const emergencyClosed = jobSummaryText(
      makeCryptoRunStepJob({
        result: {
          ...fx.cryptoRunStepFilledResult,
          halted: true,
          halt_reason: "kill_switch_triggered",
          outcome: "emergency_closed",
          kill_switch_triggered: true,
        },
      }),
    );
    expect(emergencyClosed).toContain("emergency closed");
    expect(emergencyClosed).toContain("BUY 0.025");
  });
});
