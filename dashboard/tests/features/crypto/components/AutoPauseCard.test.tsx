import { MantineProvider } from "@mantine/core";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { deskTheme } from "@/theme/theme";
import { describe, expect, it } from "vitest";
import { AutoPauseCard } from "@/features/crypto/components/AutoPauseCard";
import * as fx from "@tests/support/fixtures";
import { mockApi, renderAt } from "@tests/support/mockApi";

const PAUSES = "GET /api/crypto/strategies/pauses";
const RESUME = "POST /api/crypto/strategies/spot_paper/crypto_meanrev_4h/resume";

describe("AutoPauseCard", () => {
  it("states the rule and shows each strategy's numbers", async () => {
    mockApi({ [PAUSES]: { body: fx.cryptoStrategyPauses } });
    renderAt(<AutoPauseCard hasSession />, "/crypto");
    const card = await screen.findByTestId("auto-pause-card");
    expect(
      await within(card).findByText(/falls 10R below its peak, or its average is still negative after 40 trades/),
    ).toBeInTheDocument();
    const active = within(card).getByTestId("auto-pause-row-testnet-crypto_trend_4h");
    expect(within(active).getByText("Active")).toBeInTheDocument();
    expect(within(active).getByText("12")).toBeInTheDocument();
    expect(within(active).getByText("+1.50R")).toBeInTheDocument();
    expect(within(active).getByText("3.2R of 10R")).toBeInTheDocument();
    expect(within(active).getByText("+0.13R (needs 40 trades, 28 to go)")).toBeInTheDocument();
    expect(within(active).queryByRole("button", { name: /resume/i })).toBeNull();
    const paused = within(card).getByTestId("auto-pause-row-spot_paper-crypto_meanrev_4h");
    expect(within(paused).getByText("Paused")).toBeInTheDocument();
    expect(within(paused).getByText("fell 10.4R below its peak (limit 10R)")).toBeInTheDocument();
    expect(within(paused).getByRole("button", { name: /resume/i })).toBeEnabled();
  });

  it("does not show numbers when the history is incomplete", async () => {
    mockApi({
      [PAUSES]: {
        body: {
          ...fx.cryptoStrategyPauses,
          rows: [
            fx.pauseRow({
              evaluated: false,
              trades_since_resume: null,
              cumulative_r: null,
              drawdown_r: null,
              expectancy_r: null,
            }),
          ],
          warnings: ["2 trades could not be priced"],
        },
      },
    });
    renderAt(<AutoPauseCard hasSession />, "/crypto");
    const row = await screen.findByTestId("auto-pause-row-testnet-crypto_trend_4h");
    expect(within(row).getByText("not evaluated: trade history incomplete")).toBeInTheDocument();
    expect(within(row).queryByText(/of 10R/)).toBeNull();
    expect(screen.getByText("2 trades could not be priced")).toBeInTheDocument();
  });

  it("disables Resume without a session", async () => {
    mockApi({ [PAUSES]: { body: fx.cryptoStrategyPauses } });
    renderAt(<AutoPauseCard hasSession={false} />, "/crypto");
    expect(await screen.findByRole("button", { name: /resume/i })).toBeDisabled();
  });

  it("resumes only after typing RESUME and a reason, then refreshes", async () => {
    let resumed = false;
    const calls = mockApi({
      [PAUSES]: () => ({
        body: resumed
          ? { ...fx.cryptoStrategyPauses, rows: [fx.pauseRow()] }
          : fx.cryptoStrategyPauses,
      }),
      [RESUME]: () => {
        resumed = true;
        return {
          body: {
            desk: "spot_paper",
            strategy: "crypto_meanrev_4h",
            paused: false,
            resumed_at: "2024-02-02T00:00:00Z",
            resume_reason: "checked",
          },
        };
      },
    });
    const user = userEvent.setup();
    let refreshed = 0;
    renderAt(
      <AutoPauseCard
        hasSession
        onResumed={() => {
          refreshed += 1;
        }}
      />,
      "/crypto",
    );
    await user.click(await screen.findByRole("button", { name: /resume/i }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByText(/can open new trades again; its record restarts from now/)).toBeInTheDocument();
    const confirm = within(dialog).getByRole("button", { name: /confirm resume/i });
    expect(confirm).toBeDisabled();
    await user.type(within(dialog).getByLabelText(/type RESUME/i), "RESUME");
    expect(confirm).toBeDisabled();
    await user.type(within(dialog).getByLabelText(/reason/i), "checked");
    expect(confirm).toBeEnabled();
    await user.click(confirm);
    await waitFor(() => {
      expect(refreshed).toBe(1);
    });
    const post = calls.find((c) => c.method === "POST");
    expect(post?.body).toEqual({ confirm: "RESUME", reason: "checked" });
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).toBeNull();
    });
    await waitFor(() => {
      expect(screen.queryByRole("button", { name: /^resume$/i })).toBeNull();
    });
  });

  it("shows the backend detail when resuming fails", async () => {
    mockApi({
      [PAUSES]: { body: fx.cryptoStrategyPauses },
      [RESUME]: { status: 409, body: { detail: "crypto_meanrev_4h is not paused" } },
    });
    const user = userEvent.setup();
    renderAt(<AutoPauseCard hasSession />, "/crypto");
    await user.click(await screen.findByRole("button", { name: /resume/i }));
    const dialog = await screen.findByRole("dialog");
    await user.type(within(dialog).getByLabelText(/type RESUME/i), "RESUME");
    await user.type(within(dialog).getByLabelText(/reason/i), "why");
    await user.click(within(dialog).getByRole("button", { name: /confirm resume/i }));
    expect(await within(dialog).findByText("crypto_meanrev_4h is not paused")).toBeInTheDocument();
  });

  it("reloads when the refresh key changes", async () => {
    const calls = mockApi({ [PAUSES]: { body: fx.cryptoStrategyPauses } });
    const wrap = (key: number) => (
      <MantineProvider theme={deskTheme}>
        <MemoryRouter>
          <AutoPauseCard hasSession refreshKey={key} />
        </MemoryRouter>
      </MantineProvider>
    );
    const { rerender } = render(wrap(0));
    await screen.findByTestId("auto-pause-card");
    await screen.findByTestId("auto-pause-row-testnet-crypto_trend_4h");
    rerender(wrap(1));
    await waitFor(() => {
      expect(calls.filter((c) => c.method === "GET").length).toBe(2);
    });
  });

  it("hides Resume on a paused row that can't be resumed (unreadable pause records)", async () => {
    const held = fx.pauseRow({
      paused: true,
      resumable: false,
      reason: "Pause records can't be read; every strategy is held for safety until a developer repairs them",
    });
    mockApi({ [PAUSES]: { body: { ...fx.cryptoStrategyPauses, rows: [held] } } });
    renderAt(<AutoPauseCard hasSession />, "/crypto");
    const row = await screen.findByTestId("auto-pause-row-testnet-crypto_trend_4h");
    expect(within(row).getByText("Paused")).toBeInTheDocument();
    expect(within(row).getByText(/until a developer repairs them/)).toBeInTheDocument();
    expect(within(row).queryByRole("button", { name: /resume/i })).toBeNull();
  });

  it("warns prominently when strategies can't be judged", async () => {
    const attention =
      "Auto-pause can't judge 1 strategy because the trade history is incomplete; it keeps trading unjudged.";
    mockApi({
      [PAUSES]: { body: { ...fx.cryptoStrategyPauses, unevaluated: 1, attention } },
    });
    renderAt(<AutoPauseCard hasSession />, "/crypto");
    const card = await screen.findByTestId("auto-pause-card");
    const banner = await within(card).findByTestId("auto-pause-attention");
    expect(banner).toHaveTextContent(attention);
  });

  it("shows a data hold as Held, when it started and how many bars failed, with no Resume", async () => {
    const held = fx.pauseRow({
      evaluated: false,
      data_hold: true,
      unjudged_since: "2027-01-01T08:00:00Z",
      failed_checks: 6,
      trades_since_resume: null,
      cumulative_r: null,
      drawdown_r: null,
      expectancy_r: null,
      assumed_loss_trades: null,
    });
    mockApi({ [PAUSES]: { body: { ...fx.cryptoStrategyPauses, rows: [held], unevaluated: 1, data_holds: 1 } } });
    renderAt(<AutoPauseCard hasSession />, "/crypto");
    const row = await screen.findByTestId("auto-pause-row-testnet-crypto_trend_4h");
    expect(within(row).getByText("Held")).toBeInTheDocument();
    expect(row).toHaveTextContent("trade history unavailable since");
    expect(row).toHaveTextContent("6 bars unjudged");
    expect(row).toHaveTextContent("lifts by itself");
    expect(within(row).queryByText("Active")).toBeNull();
    expect(within(row).queryByRole("button", { name: /resume/i })).toBeNull();
  });

  it("says when unpriced trades are counted as losses", async () => {
    mockApi({
      [PAUSES]: {
        body: { ...fx.cryptoStrategyPauses, rows: [fx.pauseRow({ assumed_loss_trades: 2 })] },
      },
    });
    renderAt(<AutoPauseCard hasSession />, "/crypto");
    const row = await screen.findByTestId("auto-pause-row-testnet-crypto_trend_4h");
    expect(row).toHaveTextContent("incl. 2 unpriced counted as \u22121R");
  });
});
