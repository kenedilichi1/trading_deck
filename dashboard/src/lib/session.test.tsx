import { render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, useLocation } from "react-router-dom";
import { App } from "../App";
import * as ctl from "../test/controlFixtures";
import * as fx from "../test/fixtures";
import { mockApi, SESSION_CSRF, withSession } from "../test/mockApi";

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
  it("trades the ?token= for a session and strips it from the URL", async () => {
    const calls = mockApi({
      ...shellRoutes,
      "POST /api/session": { body: { active: true, csrf: SESSION_CSRF } },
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
    expect(screen.queryByText(/open the link printed by/i)).not.toBeInTheDocument();
  });

  it("disables write controls without a session and says how to get one", async () => {
    mockApi({ ...shellRoutes, "GET /api/session": { body: { active: false, csrf: null } } });
    open(`/run?run=${encodeURIComponent(fx.RUN_ID)}`);
    expect(await screen.findAllByText(/open the link printed by/i)).not.toHaveLength(0);
    expect(screen.getByRole("button", { name: "Start backtest" })).toBeDisabled();
  });

  it("keeps read-only pages working when the token is wrong", async () => {
    mockApi({ ...shellRoutes, "POST /api/session": { status: 401, body: { detail: "wrong token" } } });
    open(`/?run=${encodeURIComponent(fx.RUN_ID)}&token=stale`);
    expect(await screen.findByTestId("balance")).toBeInTheDocument();
  });

  it("lets the kill switch be engaged without a session", async () => {
    const calls = mockApi({
      ...shellRoutes,
      "GET /api/session": { body: { active: false, csrf: null } },
      "GET /api/system": { body: fx.system },
      "POST /api/kill-switch": { body: { engaged: true, reason: "stop" } },
    });
    open(`/system?run=${encodeURIComponent(fx.RUN_ID)}`);
    expect(await screen.findByRole("button", { name: "Engage kill switch" })).toBeEnabled();
    expect(calls.some((c) => c.url.pathname === "/api/system")).toBe(true);
  });
});
