import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { App } from "../App";
import * as ctl from "../test/controlFixtures";
import * as fx from "../test/fixtures";
import { mockApi, renderAt, SESSION_CSRF, withSession } from "../test/mockApi";

const path = `/strategies?run=${encodeURIComponent(fx.RUN_ID)}`;

function routes(extra: Parameters<typeof mockApi>[0] = {}) {
  return {
    "GET /api/runs": { body: [fx.run] },
    "GET /api/overview": { body: fx.overview },
    "GET /api/equity": { body: fx.equity },
    "GET /api/strategies": { body: ctl.strategies },
    "GET /api/jobs": { body: [] },
    "GET /api/settings/risk": { body: ctl.riskSettings },
    ...withSession,
    ...extra,
  };
}

describe("Strategies page", () => {
  it("lists baselines and inbox with status, errors, warnings and the baseline to beat", async () => {
    mockApi(routes());
    renderAt(<App />, path);
    const baseline = await screen.findByRole("row", { name: /ema_cross/ });
    expect(within(baseline).getByText("baseline")).toBeInTheDocument();
    expect(within(baseline).getByText("ok")).toBeInTheDocument();
    const inbox = screen.getByRole("row", { name: /new_idea/ });
    expect(within(inbox).getByText("inbox")).toBeInTheDocument();
    expect(within(inbox).getByText("invalid")).toBeInTheDocument();
    expect(inbox).toHaveTextContent("unknown block foo");
    expect(inbox).toHaveTextContent("no stop distance");
    expect(inbox).toHaveTextContent("GBPUSD: ema_cross");
  });

  it("shows the latest backtest metrics", async () => {
    mockApi(routes());
    renderAt(<App />, path);
    const baseline = await screen.findByRole("row", { name: /ema_cross/ });
    expect(baseline).toHaveTextContent("EURUSD");
    expect(baseline).toHaveTextContent("1.23");
    expect(baseline).toHaveTextContent("beats the best baseline");
    expect(screen.getByRole("row", { name: /new_idea/ })).toHaveTextContent("no backtest yet");
  });

  it("starts a validate job from Validate all", async () => {
    const calls = mockApi(
      routes({ "POST /api/jobs": { body: ctl.job({ id: "v9", kind: "strategy_validate", status: "queued" }) } }),
    );
    renderAt(<App />, path);
    const button = await screen.findByRole("button", { name: "Validate all" });
    await waitFor(() => {
      expect(button).toBeEnabled();
    });
    await userEvent.click(button);
    await waitFor(() => {
      expect(calls.some((c) => c.method === "POST")).toBe(true);
    });
    const post = calls.find((c) => c.method === "POST");
    expect(post?.body).toEqual({ kind: "strategy_validate", params: { paths: [] } });
    expect(post?.headers.get("X-Desk-CSRF")).toBe(SESSION_CSRF);
  });

  it("shows the error when Validate all is refused", async () => {
    mockApi(routes({ "POST /api/jobs": { status: 422, body: { detail: "nope" } } }));
    renderAt(<App />, path);
    const button = await screen.findByRole("button", { name: "Validate all" });
    await waitFor(() => {
      expect(button).toBeEnabled();
    });
    await userEvent.click(button);
    expect(await screen.findByRole("alert")).toHaveTextContent("nope");
  });

  it("disables Validate all without a session", async () => {
    mockApi(routes({ "GET /api/session": { body: { active: false, csrf: null, required: true } } }));
    renderAt(<App />, path);
    expect(await screen.findByRole("button", { name: "Validate all" })).toBeDisabled();
    expect(await screen.findAllByText(/sign-in link/i)).not.toHaveLength(0);
  });

  it("prefills the Run page from the Backtest and Replay buttons", async () => {
    mockApi(routes());
    renderAt(<App />, path);
    const row = await screen.findByRole("row", { name: /new_idea/ });
    await userEvent.click(within(row).getByRole("button", { name: "Replay" }));
    const form = await screen.findByRole("region", { name: "Replay" });
    await waitFor(() => {
      expect(within(form).getByLabelText("Strategy")).toHaveValue("strategies/inbox/new_idea.yaml");
    });
  });

  it("opens the backtest form for that spec and keeps the run", async () => {
    const calls = mockApi(routes());
    renderAt(<App />, path);
    const row = await screen.findByRole("row", { name: /new_idea/ });
    await userEvent.click(within(row).getByRole("button", { name: "Backtest" }));
    const form = await screen.findByRole("region", { name: "Backtest" });
    await waitFor(() => {
      expect(within(form).getByLabelText("Strategy")).toHaveValue("strategies/inbox/new_idea.yaml");
    });
    expect(form).toHaveClass("prefilled");
    expect(screen.getByRole("region", { name: "Replay" })).not.toHaveClass("prefilled");
    const last = calls.filter((c) => c.url.pathname === "/api/overview").at(-1);
    expect(last?.url.searchParams.get("run")).toBe(fx.RUN_ID);
  });
});
