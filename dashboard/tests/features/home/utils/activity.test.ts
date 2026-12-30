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

  it("surfaces position_action for crypto_run_step while preserving emergency_closed and halted priority", () => {
    const closed = activitySentence(
      makeStepJob({
        result: {
          ...fx.cryptoRunStepDryRunResult,
          signal_found: false,
          signal_side: null,
          outcome: null,
          position_action: "closed",
        },
      }),
      "demo",
    );
    expect(closed).toMatch(/closed/i);
    expect(closed).toContain("BTCUSDT");
    expect(closed).not.toContain("undefined");

    const tightened = activitySentence(
      makeStepJob({
        result: {
          ...fx.cryptoRunStepDryRunResult,
          signal_found: false,
          signal_side: null,
          outcome: null,
          position_action: "stop_tightened",
        },
      }),
      "demo",
    );
    expect(tightened).toMatch(/stop tightened/i);

    const held = activitySentence(
      makeStepJob({
        result: {
          ...fx.cryptoRunStepDryRunResult,
          signal_found: false,
          signal_side: null,
          outcome: null,
          position_action: "hold",
        },
      }),
      "demo",
    );
    expect(held).toMatch(/hold/i);

    const emergencyOverPosition = activitySentence(
      makeStepJob({
        result: {
          ...fx.cryptoRunStepFilledResult,
          halted: true,
          outcome: "emergency_closed",
          position_action: "hold",
          kill_switch_triggered: true,
        },
      }),
      "demo",
    );
    expect(emergencyOverPosition).toContain("emergency closed");

    const haltedOverPosition = activitySentence(
      makeStepJob({
        result: {
          ...fx.cryptoRunStepDryRunResult,
          halted: true,
          halt_reason: "kill switch",
          outcome: null,
          position_action: "stop_tightened",
        },
      }),
      "demo",
    );
    expect(haltedOverPosition).toContain("halted");
  });
});

function makeValidateJob(overrides: Partial<Job> = {}): Job {
  return {
    id: "job-val-act-1",
    kind: "crypto_validate",
    params: {
      spec: "crypto/crypto_trend_4h.yaml",
      symbol: "BTCUSDT",
      n_folds: 3,
      start_equity: 10000,
      risk_pct: 0.5,
      max_leverage: 1,
    },
    status: "done",
    progress: 1,
    log: [],
    result: fx.cryptoValidateResult,
    error: null,
    cancel_requested: false,
    created_at: "2024-01-05T00:00:00Z",
    started_at: "2024-01-05T00:00:01Z",
    finished_at: "2024-01-05T00:00:02Z",
    ...overrides,
  };
}

describe("activitySentence for crypto_validate", () => {
  it("formats passing and failing crypto_validate jobs without undefined", () => {
    const passed = activitySentence(makeValidateJob(), "demo");
    expect(passed).toContain("crypto_trend_4h");
    expect(passed).toContain("BTCUSDT");
    expect(passed).toMatch(/\+18\.40%/);
    expect(passed).toMatch(/pass/i);
    expect(passed).not.toContain("undefined");

    const failed = activitySentence(
      makeValidateJob({ result: fx.cryptoValidateFailResult }),
      "demo",
    );
    expect(failed).toContain("crypto_trend_4h");
    expect(failed).toMatch(/-2\.35%/);
    expect(failed).toMatch(/fail/i);
    expect(failed).not.toContain("undefined");
  });

  it("formats running and errored crypto_validate jobs with human-readable job name", () => {
    expect(
      activitySentence(makeValidateJob({ status: "running", result: null }), "demo"),
    ).toBe("Crypto validation is running…");
    expect(
      activitySentence(
        makeValidateJob({ status: "failed", result: null, error: "no bars" }),
        "demo",
      ),
    ).toBe("Crypto validation stopped with an error");
  });
});
