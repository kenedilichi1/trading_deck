import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { CryptoRunStepCard } from "@/features/crypto/components/CryptoRunStepCard";
import * as fx from "@tests/support/fixtures";
import { mockApi, renderAt } from "@tests/support/mockApi";

describe("CryptoRunStepCard", () => {
  it("reports polling timeout explicitly instead of misreporting as finished without a result", async () => {
    const user = userEvent.setup();
    const onCompleted = vi.fn();
    const stuckJob = {
      id: "job-step-timeout",
      kind: "crypto_run_step",
      params: {
        spec: "crypto/crypto_trend_4h.yaml",
        symbol: "BTCUSDT",
        execution_mode: "dry_run",
        bars_source: "live",
      },
      status: "running",
      progress: 0.5,
      log: [],
      result: null,
      error: null,
      cancel_requested: false,
      created_at: "2024-01-05T00:00:00Z",
      started_at: "2024-01-05T00:00:01Z",
      finished_at: null,
    };

    mockApi({
      "POST /api/crypto/run-step": {
        body: { ...stuckJob, status: "queued" },
      },
      "GET /api/jobs": { body: [stuckJob] },
    });

    renderAt(
      <CryptoRunStepCard
        strategies={fx.cryptoStatus.strategies}
        hasSession={true}
        effectiveKilled={false}
        onCompleted={onCompleted}
        pollIntervalMs={5}
        maxPollAttempts={2}
      />,
      "/crypto",
    );

    await user.click(screen.getByRole("button", { name: /Run Crypto Cycle/i }));

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent(/timed out while still running/i);
    expect(alert).toHaveTextContent(/job-step-timeout/i);
    expect(alert).not.toHaveTextContent(/finished without/i);
    expect(onCompleted).not.toHaveBeenCalled();
  });

  it("renders FILLED, HALTED, and NO SIGNAL outcomes cleanly", async () => {
    const user = userEvent.setup();
    const onCompleted = vi.fn();

    mockApi({
      "POST /api/crypto/run-step": {
        body: {
          id: "job-step-halted",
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
          result: {
            ...fx.cryptoRunStepDryRunResult,
            halted: true,
            halt_reason: "daily loss cap reached",
            signal_found: false,
            signal_side: null,
            outcome: null,
            qty: "0",
            entry_price: null,
            stop_loss: null,
            reasons: [],
          },
          error: null,
          cancel_requested: false,
          created_at: "2024-01-05T00:00:00Z",
          started_at: "2024-01-05T00:00:01Z",
          finished_at: "2024-01-05T00:00:02Z",
        },
      },
    });

    renderAt(
      <CryptoRunStepCard
        strategies={fx.cryptoStatus.strategies}
        hasSession={true}
        effectiveKilled={false}
        onCompleted={onCompleted}
      />,
      "/crypto",
    );

    await user.click(screen.getByRole("button", { name: /Run Crypto Cycle/i }));

    const resultPanel = await screen.findByTestId("crypto-run-step-result");
    expect(within(resultPanel).getByText("HALTED")).toBeInTheDocument();
    expect(
      within(resultPanel).getByText(/Halt reason: daily loss cap reached/i),
    ).toBeInTheDocument();
    expect(within(resultPanel).getByText("None")).toBeInTheDocument();
    expect(onCompleted).toHaveBeenCalledTimes(1);
  });

  it("renders EMERGENCY CLOSED badge even when halted=true and kill_switch_triggered=true", async () => {
    const user = userEvent.setup();
    const onCompleted = vi.fn();

    mockApi({
      "POST /api/crypto/run-step": {
        body: {
          id: "job-step-emg",
          kind: "crypto_run_step",
          params: {
            spec: "crypto/crypto_trend_4h.yaml",
            symbol: "BTCUSDT",
            execution_mode: "testnet",
            bars_source: "live",
          },
          status: "done",
          progress: 1,
          log: [],
          result: {
            ...fx.cryptoRunStepFilledResult,
            halted: true,
            halt_reason: "kill_switch_triggered",
            outcome: "emergency_closed",
            kill_switch_triggered: true,
            reasons: ["post-fill stop verification failed"],
          },
          error: null,
          cancel_requested: false,
          created_at: "2024-01-05T00:00:00Z",
          started_at: "2024-01-05T00:00:01Z",
          finished_at: "2024-01-05T00:00:02Z",
        },
      },
    });

    renderAt(
      <CryptoRunStepCard
        strategies={fx.cryptoStatus.strategies}
        hasSession={true}
        effectiveKilled={false}
        onCompleted={onCompleted}
      />,
      "/crypto",
    );

    await user.click(screen.getByRole("button", { name: /Run Crypto Cycle/i }));

    const resultPanel = await screen.findByTestId("crypto-run-step-result");
    expect(
      within(resultPanel).getByText("EMERGENCY CLOSED"),
    ).toBeInTheDocument();
    expect(
      within(resultPanel).getByText(/post-fill stop verification failed/i),
    ).toBeInTheDocument();
    expect(onCompleted).toHaveBeenCalledTimes(1);
  });

  it("renders POSITION CLOSED, STOP TIGHTENED, and POSITION HELD badges for position_action", async () => {
    const user = userEvent.setup();
    const cases = [
      { action: "closed" as const, expectedBadge: "POSITION CLOSED" },
      { action: "dry_run_close" as const, expectedBadge: "DRY RUN CLOSE" },
      { action: "stop_tightened" as const, expectedBadge: "STOP TIGHTENED" },
      {
        action: "dry_run_stop_tightened" as const,
        expectedBadge: "DRY RUN STOP TIGHTENED",
      },
      { action: "hold" as const, expectedBadge: "POSITION HELD" },
    ];

    for (const testCase of cases) {
      const onCompleted = vi.fn();
      mockApi({
        "POST /api/crypto/run-step": {
          body: {
            id: `job-step-pa-${testCase.action}`,
            kind: "crypto_run_step",
            params: {
              spec: "crypto/crypto_trend_4h.yaml",
              symbol: "BTCUSDT",
              execution_mode: "testnet",
              bars_source: "live",
            },
            status: "done",
            progress: 1,
            log: [],
            result: {
              ...fx.cryptoRunStepDryRunResult,
              execution_mode: "testnet",
              signal_found: false,
              signal_side: null,
              outcome: null,
              position_action: testCase.action,
              qty: "0",
              entry_price: null,
              stop_loss: null,
              reasons: [`position action: ${testCase.action}`],
            },
            error: null,
            cancel_requested: false,
            created_at: "2024-01-05T00:00:00Z",
            started_at: "2024-01-05T00:00:01Z",
            finished_at: "2024-01-05T00:00:02Z",
          },
        },
      });

      const { unmount } = renderAt(
        <CryptoRunStepCard
          strategies={fx.cryptoStatus.strategies}
          hasSession={true}
          effectiveKilled={false}
          onCompleted={onCompleted}
        />,
        "/crypto",
      );

      await user.click(
        screen.getByRole("button", { name: /Run Crypto Cycle/i }),
      );

      const resultPanel = await screen.findByTestId("crypto-run-step-result");
      expect(
        within(resultPanel).getByText(testCase.expectedBadge),
      ).toBeInTheDocument();
      expect(onCompleted).toHaveBeenCalledTimes(1);
      unmount();
    }
  });
});
