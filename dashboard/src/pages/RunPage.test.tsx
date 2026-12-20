import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { App } from "../App";
import * as ctl from "../test/controlFixtures";
import * as fx from "../test/fixtures";
import { mockApi, renderAt, SESSION_CSRF, withSession } from "../test/mockApi";
import type { Job } from "../api/types";

const queued: Job = ctl.job({ id: "new1", kind: "backtest", status: "queued" });

function routes(extra: Parameters<typeof mockApi>[0] = {}) {
  let jobs: Job[] = [];
  return {
    "GET /api/runs": { body: [fx.run] },
    "GET /api/overview": { body: fx.overview },
    "GET /api/strategies": { body: ctl.strategies },
    "GET /api/settings/risk": { body: ctl.riskSettings },
    "GET /api/jobs": () => ({ body: jobs }),
    "POST /api/jobs": () => {
      jobs = [queued];
      return { body: queued };
    },
    ...withSession,
    ...extra,
  };
}

const path = `/run?run=${encodeURIComponent(fx.RUN_ID)}`;

async function ready() {
  await waitFor(() => {
    expect(screen.getByRole("button", { name: "Start backtest" })).toBeEnabled();
  });
}

describe("Run page", () => {
  it("fills the strategy picker from the API", async () => {
    mockApi(routes());
    renderAt(<App />, path);
    const form = await screen.findByRole("region", { name: "Backtest" });
    const picker = await within(form).findByLabelText("Strategy");
    await waitFor(() => {
      expect(within(picker).getAllByRole("option").length).toBeGreaterThan(0);
    });
    expect(within(picker).getByRole("option", { name: /ema_cross/ })).toHaveValue(
      "strategies/baselines/ema_cross.yaml",
    );
  });

  it("starts a backtest of one spec with the CSRF header and shows the job", async () => {
    const calls = mockApi(routes());
    renderAt(<App />, path);
    await ready();
    const form = screen.getByRole("region", { name: "Backtest" });
    await userEvent.click(within(form).getByRole("button", { name: "Start backtest" }));
    await waitFor(() => {
      expect(calls.some((c) => c.method === "POST" && c.url.pathname === "/api/jobs")).toBe(true);
    });
    const post = calls.find((c) => c.method === "POST" && c.url.pathname === "/api/jobs");
    expect(post?.body).toEqual({
      kind: "backtest",
      params: { spec: "strategies/baselines/ema_cross.yaml", baselines: false },
    });
    expect(post?.headers.get("X-Desk-CSRF")).toBe(SESSION_CSRF);
    const panel = await screen.findByRole("region", { name: "Jobs" });
    expect(await within(panel).findByText("queued")).toBeInTheDocument();
  });

  it("backtests all baselines", async () => {
    const calls = mockApi(routes());
    renderAt(<App />, path);
    await ready();
    const form = screen.getByRole("region", { name: "Backtest" });
    await userEvent.click(within(form).getByLabelText("All baselines"));
    expect(within(form).getByLabelText("Strategy")).toBeDisabled();
    await userEvent.click(within(form).getByRole("button", { name: "Start backtest" }));
    await waitFor(() => {
      expect(calls.some((c) => c.method === "POST")).toBe(true);
    });
    expect(calls.find((c) => c.method === "POST")?.body).toEqual({
      kind: "backtest",
      params: { baselines: true },
    });
  });

  it("starts a replay with spec, pair, dates and balance", async () => {
    const calls = mockApi(routes());
    renderAt(<App />, path);
    await ready();
    const form = screen.getByRole("region", { name: "Replay" });
    await userEvent.type(within(form).getByLabelText("Pair (optional)"), "EURUSD");
    await userEvent.type(within(form).getByLabelText("Start"), "2024-01-01");
    await userEvent.type(within(form).getByLabelText("End"), "2024-01-31");
    await userEvent.clear(within(form).getByLabelText("Balance"));
    await userEvent.type(within(form).getByLabelText("Balance"), "5000");
    await userEvent.click(within(form).getByRole("button", { name: "Start replay" }));
    await waitFor(() => {
      expect(calls.some((c) => c.method === "POST")).toBe(true);
    });
    expect(calls.find((c) => c.method === "POST")?.body).toEqual({
      kind: "replay",
      params: {
        spec: "strategies/baselines/ema_cross.yaml",
        pair: "EURUSD",
        start: "2024-01-01",
        end: "2024-01-31",
        balance: "5000",
      },
    });
  });

  it("starts a data fetch", async () => {
    const calls = mockApi(routes());
    renderAt(<App />, path);
    await ready();
    const form = screen.getByRole("region", { name: "Fetch data" });
    await userEvent.type(within(form).getByLabelText("Symbol"), "EURUSD");
    await userEvent.type(within(form).getByLabelText("Start"), "2024-01-01");
    await userEvent.type(within(form).getByLabelText("End"), "2024-01-05");
    await userEvent.click(within(form).getByRole("button", { name: "Start data fetch" }));
    await waitFor(() => {
      expect(calls.some((c) => c.method === "POST")).toBe(true);
    });
    expect(calls.find((c) => c.method === "POST")?.body).toEqual({
      kind: "data_fetch",
      params: { symbol: "EURUSD", start: "2024-01-01", end: "2024-01-05" },
    });
  });

  it("shows a 422 detail inline", async () => {
    mockApi(
      routes({ "POST /api/jobs": { status: 422, body: { detail: "end is before start" } } }),
    );
    renderAt(<App />, path);
    await ready();
    const form = screen.getByRole("region", { name: "Backtest" });
    await userEvent.click(within(form).getByRole("button", { name: "Start backtest" }));
    expect(await within(form).findByRole("alert")).toHaveTextContent("end is before start");
  });

  it("shows FastAPI's list of validation problems as text", async () => {
    mockApi(
      routes({
        "POST /api/jobs": {
          status: 422,
          body: { detail: [{ loc: ["body", "params", "start"], msg: "Field required" }] },
        },
      }),
    );
    renderAt(<App />, path);
    await ready();
    const form = screen.getByRole("region", { name: "Backtest" });
    await userEvent.click(within(form).getByRole("button", { name: "Start backtest" }));
    expect(await within(form).findByRole("alert")).toHaveTextContent(/start.*Field required/);
  });

  it("prefills the replay form from the Strategies page link", async () => {
    mockApi(routes());
    renderAt(
      <App />,
      `/run?run=${encodeURIComponent(fx.RUN_ID)}&form=replay&spec=${encodeURIComponent("strategies/inbox/new_idea.yaml")}`,
    );
    const form = await screen.findByRole("region", { name: "Replay" });
    await waitFor(() => {
      expect(within(form).getByLabelText("Strategy")).toHaveValue("strategies/inbox/new_idea.yaml");
    });
  });

  it("is reachable from the navigation", async () => {
    mockApi(routes());
    renderAt(<App />, path);
    const nav = await screen.findByRole("navigation");
    for (const name of ["Run", "Jobs", "Strategies", "Settings"]) {
      expect(within(nav).getByRole("link", { name }).getAttribute("href")).toContain("run=");
    }
  });
});
