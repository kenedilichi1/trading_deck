import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HashRouter, MemoryRouter, useLocation } from "react-router-dom";
import { App } from "../App";
import * as ctl from "../test/controlFixtures";
import * as fx from "../test/fixtures";
import { mockApi, SESSION_CSRF, withoutSignIn, withSession } from "../test/mockApi";

const shellRoutes = {
  "GET /api/runs": { body: [fx.run] },
  "GET /api/overview": { body: fx.overview },
  "GET /api/equity": { body: fx.equity },
  "GET /api/strategies": { body: ctl.strategies },
  "GET /api/settings/risk": { body: ctl.riskSettings },
  "GET /api/jobs": { body: [] },
};

function Probe() {
  const location = useLocation();
  return <output data-testid="url">{location.pathname + location.search}</output>;
}

function open(path: string) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <App />
      <Probe />
    </MemoryRouter>,
  );
}

describe("session", () => {
  it("signs in from the link the server prints, with the real hash router", async () => {
    // The sign-in link of the dashboard is http://127.0.0.1:8765/?token=... : the token is in the real
    // query string, before the #, where the hash router does not look.
    window.history.replaceState(null, "", "/?token=printed-token#/run");
    const calls = mockApi({
      ...shellRoutes,
      "POST /api/session": { body: { active: true, csrf: SESSION_CSRF, required: true } },
    });
    render(
      <HashRouter>
        <App />
      </HashRouter>,
    );
    await waitFor(() => {
      const post = calls.find((c) => c.method === "POST" && c.url.pathname === "/api/session");
      expect(post?.body).toEqual({ token: "printed-token" });
    });
    await waitFor(() => {
      expect(window.location.search).not.toContain("token");
    });
    window.history.replaceState(null, "", "/");
  });

  it("trades the ?token= for a session and strips it from the URL", async () => {
    const calls = mockApi({
      ...shellRoutes,
      "POST /api/session": { body: { active: true, csrf: SESSION_CSRF, required: true } },
    });
    open(`/run?run=${encodeURIComponent(fx.RUN_ID)}&token=secret-token`);
    await waitFor(() => {
      expect(screen.getByTestId("url").textContent).not.toContain("token");
    });
    const post = calls.find((c) => c.method === "POST" && c.url.pathname === "/api/session");
    expect(post?.body).toEqual({ token: "secret-token" });
    expect(screen.getByTestId("url").textContent).toContain("run=");
    expect(calls.some((c) => c.method === "GET" && c.url.pathname === "/api/session")).toBe(false);
  });

  it("recovers an active session after a reload", async () => {
    const calls = mockApi({ ...shellRoutes, ...withSession });
    open(`/run?run=${encodeURIComponent(fx.RUN_ID)}`);
    await waitFor(() => {
      expect(calls.some((c) => c.method === "GET" && c.url.pathname === "/api/session")).toBe(true);
    });
    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Start backtest" })).toBeEnabled();
    });
    expect(screen.queryByText(/sign-in link/i)).not.toBeInTheDocument();
  });

  it("disables write controls without a session and says how to get one", async () => {
    mockApi({ ...shellRoutes, "GET /api/session": { body: { active: false, csrf: null, required: true } } });
    open(`/run?run=${encodeURIComponent(fx.RUN_ID)}`);
    expect(await screen.findByRole("button", { name: "Start backtest" })).toBeDisabled();
    expect(screen.getAllByText(/sign-in link/i)).not.toHaveLength(0);
    // one clear banner at the top explains the greyed-out controls
    expect(screen.getByRole("status", { name: /not signed in/i })).toHaveTextContent(/sign-in link/);
    expect(document.body.textContent).not.toMatch(/desk |make dashboard/);
  });

  it("shows no sign-in banner when signed in", async () => {
    mockApi({ ...shellRoutes, ...withSession });
    open(`/run?run=${encodeURIComponent(fx.RUN_ID)}`);
    await screen.findByRole("button", { name: "Start backtest" });
    expect(screen.queryByRole("status", { name: /not signed in/i })).not.toBeInTheDocument();
  });

  it("with sign-in off there is no banner and no disabled write control", async () => {
    mockApi({ ...shellRoutes, ...withoutSignIn });
    open(`/run?run=${encodeURIComponent(fx.RUN_ID)}`);
    expect(await screen.findByRole("button", { name: "Start backtest" })).toBeEnabled();
    expect(screen.queryByRole("status", { name: /not signed in/i })).not.toBeInTheDocument();
    expect(screen.queryByText(/sign-in link/i)).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Start data fetch" })).toBeEnabled();
  });

  it("with sign-in off a write goes out without a CSRF header", async () => {
    const calls = mockApi({
      ...shellRoutes,
      ...withoutSignIn,
      "POST /api/jobs": { body: ctl.job({ id: "j1", kind: "data_fetch", status: "queued" }) },
    });
    open(`/run?run=${encodeURIComponent(fx.RUN_ID)}`);
    const region = await screen.findByRole("region", { name: "Fetch data" });
    await userEvent.type(within(region).getByLabelText("Symbol"), "EURUSD");
    await userEvent.type(within(region).getByLabelText("Start"), "2024-01-01");
    await userEvent.type(within(region).getByLabelText("End"), "2024-01-31");
    await userEvent.click(within(region).getByRole("button", { name: "Start data fetch" }));
    await waitFor(() => {
      expect(calls.some((c) => c.method === "POST" && c.url.pathname === "/api/jobs")).toBe(true);
    });
    const post = calls.find((c) => c.url.pathname === "/api/jobs" && c.method === "POST");
    expect(post?.headers.has("X-Desk-CSRF")).toBe(false);
  });

  it("keeps read-only pages working when the token is wrong", async () => {
    mockApi({ ...shellRoutes, "POST /api/session": { status: 401, body: { detail: "wrong token" } } });
    open(`/?run=${encodeURIComponent(fx.RUN_ID)}&token=stale`);
    expect(await screen.findByTestId("balance")).toBeInTheDocument();
  });

  it("lets the kill switch be engaged without a session", async () => {
    const calls = mockApi({
      ...shellRoutes,
      "GET /api/session": { body: { active: false, csrf: null, required: true } },
      "GET /api/system": { body: fx.system },
      "POST /api/kill-switch": { body: { engaged: true, reason: "stop" } },
    });
    open(`/system?run=${encodeURIComponent(fx.RUN_ID)}`);
    expect(await screen.findByRole("button", { name: "Engage kill switch" })).toBeEnabled();
    expect(calls.some((c) => c.url.pathname === "/api/system")).toBe(true);
  });
});
