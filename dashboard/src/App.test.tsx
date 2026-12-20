import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { App } from "./App";
import * as fx from "./test/fixtures";
import { mockApi, renderAt } from "./test/mockApi";

const shellRoutes = {
  "GET /api/runs": { body: [fx.run] },
  "GET /api/overview": { body: fx.overview },
  "GET /api/equity": { body: fx.equity },
};

describe("app shell", () => {
  it("shows a calm DEMO badge in demo mode", async () => {
    mockApi(shellRoutes);
    renderAt(<App />);
    await screen.findByText("DEMO");
    expect(screen.getByTestId("mode-badge")).toHaveAttribute("data-mode", "demo");
    expect(screen.queryByText("LIVE")).not.toBeInTheDocument();
  });

  it("shows an unmissable LIVE badge in live mode", async () => {
    mockApi({ ...shellRoutes, "GET /api/overview": { body: { ...fx.overview, account_mode: "live" } } });
    renderAt(<App />);
    await screen.findByText(/^LIVE/);
    expect(screen.getByTestId("mode-badge")).toHaveAttribute("data-mode", "live");
  });

  it("shows the badge on every page", async () => {
    mockApi({
      ...shellRoutes,
      "GET /api/decisions": { body: fx.emptyDecisions },
      "GET /api/trades": { body: fx.noTrades },
      "GET /api/system": { body: fx.system },
    });
    for (const path of ["/decisions", "/journal", "/system"]) {
      const { unmount } = renderAt(<App />, `${path}?run=${encodeURIComponent(fx.RUN_ID)}`);
      expect(await screen.findByText("DEMO")).toBeInTheDocument();
      unmount();
    }
  });

  it("shows a red banner when the kill switch is engaged", async () => {
    mockApi({
      ...shellRoutes,
      "GET /api/overview": {
        body: { ...fx.overview, kill_switch: { engaged: true, reason: "owner pulled the plug" } },
      },
    });
    renderAt(<App />);
    const banner = await screen.findByRole("alert");
    expect(banner).toHaveTextContent(/kill switch engaged/i);
    expect(banner).toHaveTextContent("owner pulled the plug");
  });

  it("has no banner while the kill switch is off", async () => {
    mockApi(shellRoutes);
    renderAt(<App />);
    await screen.findByTestId("mode-badge");
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("links to the four pages and keeps the run in the URL", async () => {
    mockApi(shellRoutes);
    renderAt(<App />);
    const nav = await screen.findByRole("navigation");
    for (const name of ["Overview", "Decisions", "Journal", "System"]) {
      const link = within(nav).getByRole("link", { name });
      expect(link.getAttribute("href")).toContain(`run=${encodeURIComponent(fx.RUN_ID)}`);
    }
  });

  it("lists runs in a selector and loads the chosen one", async () => {
    const other = { ...fx.run, id: "desk", label: "desk", kind: "desk" as const };
    const calls = mockApi({ ...shellRoutes, "GET /api/runs": { body: [fx.run, other] } });
    renderAt(<App />);
    const select = await screen.findByLabelText("Run");
    expect(within(select).getAllByRole("option")).toHaveLength(2);
    await userEvent.selectOptions(select, "desk");
    await waitFor(() => {
      const asked = calls.some(
        (c) => c.url.pathname === "/api/overview" && c.url.searchParams.get("run") === "desk",
      );
      expect(asked).toBe(true);
    });
  });

  it("picks the first run when the URL names none", async () => {
    const calls = mockApi(shellRoutes);
    renderAt(<App />, "/");
    await screen.findByTestId("mode-badge");
    const overviewCall = calls.find((c) => c.url.pathname === "/api/overview");
    expect(overviewCall?.url.searchParams.get("run")).toBe(fx.RUN_ID);
  });

  it("explains an empty desk when there are no runs", async () => {
    mockApi({ "GET /api/runs": { body: [] } });
    renderAt(<App />, "/");
    expect(await screen.findByText(/no runs yet/i)).toBeInTheDocument();
    // it points to the Run page, not the terminal
    expect(screen.getByRole("link", { name: /go to run/i })).toHaveAttribute("href", expect.stringContaining("/run"));
    expect(screen.queryByText(/desk replay/)).not.toBeInTheDocument();
  });

  it("shows an error when the API fails", async () => {
    mockApi({ "GET /api/runs": { status: 500, body: { detail: "boom" } } });
    renderAt(<App />, "/");
    expect(await screen.findByRole("alert")).toHaveTextContent("boom");
  });

  it("shows an error for a run that does not exist", async () => {
    mockApi({
      "GET /api/runs": { body: [fx.run] },
      "GET /api/overview": { status: 404, body: { detail: "no such run" } },
    });
    renderAt(<App />, "/?run=replay%3Aghost");
    expect(await screen.findByRole("alert")).toHaveTextContent("no such run");
  });
});
