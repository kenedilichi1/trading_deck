import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeAll, describe, expect, it } from "vitest";
import { preloadPages } from "@tests/support/preloadPages";
import { App } from "@/App";
import * as fx from "@tests/support/fixtures";
import { mockApi, renderAt } from "@tests/support/mockApi";
import { baseRoutes } from "@tests/support/routes";

beforeAll(async () => {
  await preloadPages();
}, 60_000);

describe("Redesigned dashboard", () => {
  it("shows the 8 plain-English navigation links, status light, and Home cards", async () => {
    mockApi(baseRoutes());
    renderAt(<App />, "/");

    expect(await screen.findByText("All good")).toBeInTheDocument();
    expect(screen.getByTestId("mode-badge")).toHaveTextContent("Demo");
    expect(screen.getByTestId("status-light")).toHaveTextContent("Ready");
    expect(screen.getByTestId("header-balance")).toBeInTheDocument();

    for (const label of [
      "Home",
      "Get started",
      "My money & risk",
      "Strategies",
      "Results",
      "News",
      "Market data",
      "Safety",
    ]) {
      expect(screen.getByText(label)).toBeInTheDocument();
    }
    expect(screen.getByText("Losses allowed today")).toBeInTheDocument();
    expect(screen.getByText("Down from your best")).toBeInTheDocument();
    expect(screen.getByText(/Quick actions|What to do next/)).toBeInTheDocument();
  });

  it("works cleanly without any runs yet", async () => {
    mockApi(baseRoutes({ "GET /api/runs": { body: [] }, "GET /api/reports": { body: [] } }));
    renderAt(<App />, "/");

    expect(await screen.findByText("All good")).toBeInTheDocument();
    expect(screen.getByTestId("header-balance")).toHaveTextContent("$100");
    expect(screen.getByText("None yet")).toBeInTheDocument();
  });

  it("walks through the Get started wizard steps", async () => {
    const user = userEvent.setup();
    mockApi(
      baseRoutes({
        "POST /api/preferences": {
          body: { account_balance: "100", wizard_completed: false, account_path: "demo" },
        },
      }),
    );
    renderAt(<App />, "/get-started");

    expect(await screen.findByText("How much money is this account?")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Continue" }));
    expect(await screen.findByText("How careful do you want to be?")).toBeInTheDocument();
    expect(screen.getByText("Very careful")).toBeInTheDocument();
    expect(screen.getByText("Careful")).toBeInTheDocument();
    expect(screen.getByText("Standard")).toBeInTheDocument();
  });

  it("shows dollar presets and the reality check on My money & risk", async () => {
    mockApi(baseRoutes());
    renderAt(<App />, "/risk");

    expect(await screen.findByText("Your current limits on $100")).toBeInTheDocument();
    expect(screen.getByText(/Reality check for \$100/)).toBeInTheDocument();
    expect(screen.getByText("Very careful")).toBeInTheDocument();
    expect(screen.getByText("Careful")).toBeInTheDocument();
    expect(screen.getByText("Standard")).toBeInTheDocument();
  });

  it("shows strategy cards with tradeability badge and two clear buttons", async () => {
    mockApi(baseRoutes());
    renderAt(<App />, "/strategies");

    expect((await screen.findAllByRole("button", { name: "Test on history" })).length).toBeGreaterThan(0);
    expect(screen.getAllByRole("button", { name: "Practice run" }).length).toBeGreaterThan(0);
  });

  it("shows plain-English headline on Results page", async () => {
    mockApi(baseRoutes());
    renderAt(<App />, "/results");

    expect(await screen.findByText(/Over 3 months:/)).toBeInTheDocument();
    expect(screen.getByText(/36 trades/)).toBeInTheDocument();
    expect(screen.getByText(/Better than doing nothing: Yes/)).toBeInTheDocument();
  });

  it("shows Stop all trading on Safety and Resume only while stopped", async () => {
    const user = userEvent.setup();
    const calls = mockApi(
      baseRoutes({
        "GET /api/system": {
          body: { ...fx.system, kill_switch: { engaged: true, reason: "owner check" } },
        },
        "POST /api/kill-switch/clear": { body: { engaged: false, reason: null } },
      }),
    );
    renderAt(<App />, "/safety");

    expect(await screen.findByText("Trading is stopped")).toBeInTheDocument();
    const resumeBtn = screen.getByRole("button", { name: "Resume trading" });
    await user.click(resumeBtn);

    const confirmBtn = await screen.findByRole("button", { name: "Confirm resume" });
    expect(confirmBtn).toBeDisabled();
    await user.type(screen.getByLabelText("Type CLEAR to confirm"), "CLEAR");
    await user.type(screen.getByLabelText(/Reason/), "all checked");
    expect(confirmBtn).toBeEnabled();
    await user.click(confirmBtn);

    await waitFor(() => {
      expect(calls.some((c) => c.method === "POST" && c.url.pathname === "/api/kill-switch/clear")).toBe(true);
    });
  });
});
