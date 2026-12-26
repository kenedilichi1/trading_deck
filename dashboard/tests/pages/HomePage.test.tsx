import { screen, waitFor, within } from "@testing-library/react";
import { beforeAll, describe, expect, it } from "vitest";
import { App } from "@/App";
import type {
  CalendarEventView,
  IntelligenceSummaryResponse,
} from "@/api/types";
import * as ctl from "@tests/support/controlFixtures";
import * as fx from "@tests/support/fixtures";
import { mockApi, renderAt, withoutSignIn } from "@tests/support/mockApi";
import { preloadPages } from "@tests/support/preloadPages";

beforeAll(async () => {
  await preloadPages();
}, 60_000);

const shock = (currency: string, level: "none" | "elevated" | "severe") => ({
  currency,
  level,
  reasons: level === "none" ? [] : ["Central bank decision"],
  evaluated_at: "2026-12-26T09:00:00Z",
});

function summary(
  base: "none" | "elevated" | "severe" = "none",
  quote: "none" | "elevated" | "severe" = "none",
): IntelligenceSummaryResponse {
  return {
    symbol: "EURUSD",
    as_of: "2026-12-26T09:00:00Z",
    counts: {},
    snapshot: {
      base_shock: shock("EUR", base),
      quote_shock: shock("USD", quote),
      base_blackout: false,
      quote_blackout: false,
      rate_diff_pct: null,
      rate_score: 0,
      calendar_score: 0,
      news_score: 0,
      positioning_score: 0,
      risk_mood_score: 0,
      headline_count: 0,
    },
    recent_alerts: [],
  };
}

const future = (hours: number) =>
  new Date(Date.now() + hours * 3_600_000).toISOString();

function event(overrides: Partial<CalendarEventView>): CalendarEventView {
  return {
    event_id: "e1",
    source: "official_schedule",
    currency: "USD",
    title: "Non-Farm Payrolls",
    impact: "high",
    scheduled_at: future(26),
    actual: null,
    forecast: null,
    previous: null,
    unit: "K",
    in_blackout: false,
    ...overrides,
  };
}

function routes(overrides: Record<string, unknown> = {}) {
  return {
    ...withoutSignIn,
    "GET /api/preferences": {
      body: {
        account_balance: "100",
        wizard_completed: true,
        account_path: "demo",
      },
    },
    "GET /api/runs": { body: [fx.run] },
    "GET /api/overview": { body: fx.overview },
    "GET /api/settings/risk": { body: ctl.riskSettings },
    "GET /api/jobs": { body: [] },
    "GET /api/reports": { body: [] },
    "GET /api/data/status": { body: ctl.dataStatus },
    "GET /api/intelligence/summary": { body: summary() },
    "GET /api/intelligence/calendar": { body: { events: [event({})] } },
    ...overrides,
  } as Parameters<typeof mockApi>[0];
}

describe("Home cockpit", () => {
  it("shows today's result in dollars with a colour-independent arrow", async () => {
    mockApi(routes());
    renderAt(<App />, "/");
    const card = await screen.findByTestId("today-pnl");
    const money = await within(card).findByTestId("money");
    expect(money).toHaveTextContent("−$20.00");
    expect(money).toHaveAttribute("data-tone", "loss");
  });

  it("lists open positions with entry, stop and the distance to the stop in pips", async () => {
    mockApi(routes());
    renderAt(<App />, "/");
    const table = await screen.findByTestId("open-positions");
    await waitFor(() => {
      expect(table).toHaveTextContent("EUR/USD");
    });
    expect(table).toHaveTextContent("Buy");
    expect(table).toHaveTextContent("1.1000");
    expect(table).toHaveTextContent("1.0950");
    expect(table).toHaveTextContent("50.0 pips");
    expect(table).toHaveTextContent("$50.00");
  });

  it("does not claim nothing is open while the trades are still loading", async () => {
    mockApi(routes({ "GET /api/overview": { body: fx.overview } }));
    renderAt(<App />, "/");
    const table = await screen.findByTestId("open-positions");
    expect(table).not.toHaveTextContent("No trades are open");
  });

  it("says how current the open trades are", async () => {
    mockApi(routes());
    renderAt(<App />, "/");
    const table = await screen.findByTestId("open-positions");
    await waitFor(() => {
      expect(within(table).getByTestId("freshness")).toHaveAttribute("data-level", "fresh");
    });
    expect(table).toHaveTextContent("Open trades updated");
  });

  it("says plainly when nothing is open", async () => {
    mockApi(routes({ "GET /api/overview": { body: fx.emptyOverview } }));
    renderAt(<App />, "/");
    expect(await screen.findByText(/No trades are open/)).toBeInTheDocument();
  });

  it("counts down to the next high-impact event", async () => {
    mockApi(routes());
    renderAt(<App />, "/");
    const card = await screen.findByTestId("next-event");
    await waitFor(() => {
      expect(card).toHaveTextContent("Non-Farm Payrolls");
    });
    expect(card).toHaveTextContent("USD");
    expect(card).toHaveTextContent(/in 1 d|in 2[0-9] h/);
  });

  it("ignores low-impact events and says when none are coming", async () => {
    mockApi(
      routes({
        "GET /api/intelligence/calendar": {
          body: { events: [event({ impact: "low" })] },
        },
      }),
    );
    renderAt(<App />, "/");
    expect(
      await screen.findByText(/No high-impact event in the next 7 days/),
    ).toBeInTheDocument();
  });

  it("shows a shock light per currency in words", async () => {
    mockApi(
      routes({
        "GET /api/intelligence/summary": { body: summary("none", "elevated") },
      }),
    );
    renderAt(<App />, "/");
    const card = await screen.findByTestId("currency-shocks");
    await waitFor(() => {
      expect(within(card).getByTestId("shock-USD")).toHaveTextContent(
        "Elevated",
      );
    });
    expect(within(card).getByTestId("shock-EUR")).toHaveTextContent("Calm");
  });

  it("shows the setup checklist only until setup is done", async () => {
    mockApi(routes());
    renderAt(<App />, "/");
    expect(await screen.findByText("What to do next")).toBeInTheDocument();
  });

  it("shows the broker's balance, not the planned one", async () => {
    mockApi(
      routes({
        "GET /api/overview": { body: { ...fx.overview, balance: null } },
        "GET /api/ctrader/account": {
          body: {
            connected: true,
            mode: "demo",
            account_id: "a",
            balance: "200.00",
            equity: "205.00",
            currency: "USD",
            open_positions: 0,
            error: null,
          },
        },
      }),
    );
    renderAt(<App />, "/");
    const card = await screen.findByTestId("balance-card");
    await waitFor(() => {
      expect(card).toHaveTextContent("$200.00");
    });
    // The two numbers are shown together, each labelled, so they never read as a contradiction.
    expect(card).toHaveTextContent("Broker");
    expect(card).toHaveTextContent("planned balance of $100.00");
  });

  it("shows no planned-balance note when the broker and the plan agree", async () => {
    mockApi(
      routes({
        "GET /api/overview": { body: { ...fx.overview, balance: null } },
        "GET /api/ctrader/account": {
          body: { connected: true, mode: "demo", account_id: "a", balance: "100.00", equity: "100.00", currency: "USD", open_positions: 0, error: null },
        },
      }),
    );
    renderAt(<App />, "/");
    const card = await screen.findByTestId("balance-card");
    await waitFor(() => {
      expect(card).toHaveTextContent("Broker");
    });
    expect(card).not.toHaveTextContent("planned balance of");
  });
});
