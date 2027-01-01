import { screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { ResearchHonestyCard } from "@/features/research/components/ResearchHonestyCard";
import * as fx from "@tests/support/fixtures";
import { mockApi, renderAt } from "@tests/support/mockApi";

describe("ResearchHonestyCard", () => {
  it("shows one row per strategy family with trials, Sharpe, chance it is real, PBO and the verdict", async () => {
    const calls = mockApi({ "GET /api/research/honesty": { body: fx.researchHonesty } });
    renderAt(<ResearchHonestyCard strategy="london_breakout" />, "/research");
    const row = await screen.findByTestId("honesty-row-london_breakout");
    expect(calls[0]?.url.searchParams.get("strategy")).toBe("london_breakout");
    expect(within(row).getByText("14")).toBeInTheDocument();
    expect(within(row).getByText("0.60")).toBeInTheDocument();
    expect(within(row).getByTestId("honesty-dsr")).toHaveTextContent("38%");
    expect(within(row).getByText("45% across 14 variants")).toBeInTheDocument();
    expect(within(row).getByText("After 14 tries, the best Sharpe 0.60 has a 38% chance of being real skill, not luck. Probability of backtest overfitting: 45% across 14 variants.")).toBeInTheDocument();
    expect(
      screen.getByText("The more variants you try, the more likely the best one is luck. This adjusts for that."),
    ).toBeInTheDocument();
    expect(screen.getAllByTestId(/^honesty-row-/)).toHaveLength(4);
  });

  it("colours the chance: teal at 95% or more, red under 50%, neutral between", async () => {
    mockApi({ "GET /api/research/honesty": { body: fx.researchHonesty } });
    renderAt(<ResearchHonestyCard />, "/research");
    await screen.findByTestId("honesty-row-ema_cross");
    const dsr = (name: string) => within(screen.getByTestId(`honesty-row-${name}`)).getByTestId("honesty-dsr");
    expect(dsr("ema_cross")).toHaveAttribute("data-color", "teal");
    expect(dsr("range_fade")).toHaveAttribute("data-color", "red");
    expect(dsr("london_breakout")).toHaveAttribute("data-color", "red");
  });

  it("shows the PBO note when there is no PBO, and 'not enough trials yet' when the chance is unknown", async () => {
    mockApi({ "GET /api/research/honesty": { body: fx.researchHonesty } });
    renderAt(<ResearchHonestyCard />, "/research");
    const ema = await screen.findByTestId("honesty-row-ema_cross");
    expect(within(ema).getByText("Needs at least 4 variants to estimate.")).toBeInTheDocument();
    const asian = screen.getByTestId("honesty-row-asian_sweep");
    expect(within(asian).getByTestId("honesty-dsr")).toHaveTextContent("not enough trials yet");
    expect(within(asian).getByTestId("honesty-dsr")).toHaveAttribute("data-color", "neutral");
  });

  it("explains an empty record in plain words", async () => {
    mockApi({
      "GET /api/research/honesty": { body: { families: [], trials_recorded: 0, note: "" } },
    });
    renderAt(<ResearchHonestyCard />, "/research");
    expect(
      await screen.findByText("No research runs recorded yet. Backtests and validations you run are counted here."),
    ).toBeInTheDocument();
  });

  it("shows the error when the request fails", async () => {
    mockApi({ "GET /api/research/honesty": { status: 500, body: { detail: "boom" } } });
    renderAt(<ResearchHonestyCard />, "/research");
    await waitFor(() => {
      expect(screen.getByText(/boom/)).toBeInTheDocument();
    });
  });
});
