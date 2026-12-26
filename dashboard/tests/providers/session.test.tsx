import { MantineProvider } from "@mantine/core";
import { render, screen, waitFor } from "@testing-library/react";
import { HashRouter, MemoryRouter, useLocation } from "react-router-dom";
import { App } from "@/App";
import * as ctl from "@tests/support/controlFixtures";
import * as fx from "@tests/support/fixtures";
import { mockApi, SESSION_CSRF, withoutSignIn, withSession } from "@tests/support/mockApi";
import { deskTheme } from "@/theme/theme";

const shellRoutes = {
  "GET /api/preferences": {
    body: { account_balance: "100", wizard_completed: false, account_path: "demo" },
  },
  "GET /api/runs": { body: [fx.run] },
  "GET /api/overview": { body: fx.overview },
  "GET /api/equity": { body: fx.equity },
  "GET /api/strategies": { body: ctl.strategies },
  "GET /api/settings/risk": { body: ctl.riskSettings },
  "GET /api/jobs": { body: [] },
  "GET /api/reports": { body: [] },
  "GET /api/data/status": {
    body: { symbol: "EURUSD", sources: [], timeframes: [], days_needing_rebuild: [] },
  },
};

function Probe() {
  const location = useLocation();
  return <output data-testid="url">{location.pathname + location.search}</output>;
}

function open(path: string) {
  return render(
    <MantineProvider theme={deskTheme}>
      <MemoryRouter initialEntries={[path]}>
        <App />
        <Probe />
      </MemoryRouter>
    </MantineProvider>,
  );
}

describe("session", () => {
  it("signs in from the link the server prints, with the real hash router", async () => {
    window.history.replaceState(null, "", "/?token=printed-token#/strategies");
    const calls = mockApi({
      ...shellRoutes,
      "POST /api/session": { body: { active: true, csrf: SESSION_CSRF, required: true } },
    });
    render(
      <MantineProvider theme={deskTheme}>
        <HashRouter>
          <App />
        </HashRouter>
      </MantineProvider>,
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
    open(`/strategies?run=${encodeURIComponent(fx.RUN_ID)}&token=secret-token`);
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
    open(`/strategies?run=${encodeURIComponent(fx.RUN_ID)}`);
    await waitFor(() => {
      expect(calls.some((c) => c.method === "GET" && c.url.pathname === "/api/session")).toBe(true);
    });
    await waitFor(() => {
      expect(screen.getAllByRole("button", { name: "Test on history" })[0]).toBeEnabled();
    });
    expect(screen.queryByText(/sign-in link/i)).not.toBeInTheDocument();
  });

  it("disables write controls without a session and says how to get one", async () => {
    mockApi({ ...shellRoutes, "GET /api/session": { body: { active: false, csrf: null, required: true } } });
    open(`/strategies?run=${encodeURIComponent(fx.RUN_ID)}`);
    expect((await screen.findAllByRole("button", { name: "Test on history" }))[0]).toBeDisabled();
    expect(screen.getAllByText(/sign-in link/i)).not.toHaveLength(0);
    expect(screen.getByRole("status", { name: /not signed in/i })).toHaveTextContent(/sign-in link/);
  });

  it("shows no sign-in banner when signed in", async () => {
    mockApi({ ...shellRoutes, ...withSession });
    open(`/strategies?run=${encodeURIComponent(fx.RUN_ID)}`);
    await screen.findAllByRole("button", { name: "Test on history" });
    expect(screen.queryByRole("status", { name: /not signed in/i })).not.toBeInTheDocument();
  });

  it("with sign-in off there is no banner and no disabled write control", async () => {
    mockApi({ ...shellRoutes, ...withoutSignIn });
    open(`/strategies?run=${encodeURIComponent(fx.RUN_ID)}`);
    expect((await screen.findAllByRole("button", { name: "Test on history" }))[0]).toBeEnabled();
    expect(screen.queryByRole("status", { name: /not signed in/i })).not.toBeInTheDocument();
    expect(screen.queryByText(/sign-in link/i)).not.toBeInTheDocument();
  });

  it("keeps read-only pages working when the token is wrong", async () => {
    mockApi({ ...shellRoutes, "POST /api/session": { status: 401, body: { detail: "wrong token" } } });
    open(`/?run=${encodeURIComponent(fx.RUN_ID)}&token=stale`);
    expect(await screen.findByTestId("balance")).toBeInTheDocument();
  });

  it("lets trading be stopped without a session", async () => {
    const calls = mockApi({
      ...shellRoutes,
      "GET /api/session": { body: { active: false, csrf: null, required: true } },
      "GET /api/system": { body: fx.system },
      "POST /api/kill-switch": { body: { engaged: true, reason: "stop" } },
    });
    open(`/safety?run=${encodeURIComponent(fx.RUN_ID)}`);
    expect(await screen.findByRole("button", { name: "Stop all trading" })).toBeEnabled();
    expect(calls.some((c) => c.url.pathname === "/api/system")).toBe(true);
  });
});
