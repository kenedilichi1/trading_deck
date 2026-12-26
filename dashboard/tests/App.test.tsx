import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeAll, describe, expect, it } from "vitest";
import { preloadPages } from "@tests/support/preloadPages";
import { App } from "@/App";
import type { ReportDetail, ReportSummary } from "@/api/types";
import * as ctl from "@tests/support/controlFixtures";
import * as fx from "@tests/support/fixtures";
import { mockApi, renderAt, withoutSignIn } from "@tests/support/mockApi";

const reportSummary: ReportSummary = {
  id: "london_breakout-EURUSD-20240401T000000Z",
  strategy: "london_breakout",
  version: 1,
  source: "Morning breakout",
  pair: "EURUSD",
  timeframe: "M15",
  generated_at: "2024-04-01T00:00:00Z",
  first_bar: "2024-01-01T00:00:00Z",
  last_bar: "2024-03-31T00:00:00Z",
  bars: 500,
  metrics: {
    net_pnl: 4.1,
    return_pct: 4.1,
    cagr_pct: 16,
    max_drawdown_pct: 2,
    sharpe: 1.2,
    profit_factor: 1.5,
    win_rate_pct: 55,
    trades: 36,
    average_r: 0.4,
    exposure_pct: 12,
  },
  verdict: "beats ema_crossover",
  beats_baseline: true,
};

const reportDetail: ReportDetail = {
  ...reportSummary,
  baseline_comparison: { beats: true, verdict: "beats ema_crossover" },
  trades: [
    {
      side: "buy",
      entry_time: "2024-01-03T09:15:00Z",
      exit_time: "2024-01-03T12:00:00Z",
      pnl: 2.0,
      exit_reason: "take_profit",
    },
  ],
  skipped: {},
  limit_warning: null,
  limit_breaches: [],
  missing_trade_days_count: 0,
  data_source: "dukascopy",
  equity_daily: [
    { trade_date: null, time: "2024-01-01T00:00:00Z", equity: 100 },
    { trade_date: "2024-02-01", time: "2024-02-01T00:00:00Z", equity: 105 },
    { trade_date: "2024-03-31", time: "2024-03-31T00:00:00Z", equity: 104.1 },
  ],
};

function baseRoutes(overrides: Record<string, unknown> = {}) {
  return {
    ...withoutSignIn,
    "GET /api/preferences": {
      body: { account_balance: "100", wizard_completed: false, account_path: "demo" },
    },
    "GET /api/runs": { body: [fx.run] },
    "GET /api/overview": { body: fx.overview },
    "GET /api/equity": { body: fx.equity },
    "GET /api/trades": { body: fx.trades },
    "GET /api/decisions": { body: fx.decisionsPage },
    "GET /api/settings/risk": { body: ctl.riskSettings },
    "GET /api/settings/risk/audit": { body: [] },
    "GET /api/strategies": { body: ctl.strategies },
    "GET /api/jobs": { body: [] },
    "GET /api/reports": { body: [reportSummary] },
    "GET /api/reports/london_breakout-EURUSD-20240401T000000Z": { body: reportDetail },
    "GET /api/data/status": {
      body: {
        symbol: "EURUSD",
        sources: ["dukascopy"],
        timeframes: [{ timeframe: "M1", bars: 1000, first_time: "2024-01-01T00:00:00Z", last_time: "2024-03-31T00:00:00Z" }],
        days_needing_rebuild: [],
      },
    },
    "GET /api/system": { body: fx.system },
    ...overrides,
  } as Parameters<typeof mockApi>[0];
}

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

    // The page loads on demand (code splitting), so allow for its first load.
    await waitFor(
      () => {
        expect(screen.getByText(/Over 3 months:/)).toBeInTheDocument();
      },
      { timeout: 8000 },
    );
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
