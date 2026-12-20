import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { App } from "../App";
import type { DataStatus } from "../api/types";
import * as ctl from "../test/controlFixtures";
import * as fx from "../test/fixtures";
import { mockApi, renderAt, withoutSignIn, withSession } from "../test/mockApi";

const path = `/data?run=${encodeURIComponent(fx.RUN_ID)}`;

function routes(status: DataStatus = ctl.dataStatus, extra: Parameters<typeof mockApi>[0] = {}) {
  return {
    "GET /api/runs": { body: [fx.run] },
    "GET /api/overview": { body: fx.overview },
    "GET /api/settings/risk": { body: ctl.riskSettings },
    "GET /api/jobs": { body: [] },
    "GET /api/data/status": { body: status },
    ...withoutSignIn,
    ...extra,
  };
}

describe("Data page", () => {
  it("shows a status table with a row per timeframe: bars, first and last time", async () => {
    const calls = mockApi(routes());
    renderAt(<App />, path);
    const table = await screen.findByRole("table", { name: "Stored bars" });
    const rows = within(table).getAllByRole("row");
    expect(rows).toHaveLength(6); // header + M1, M15, H1, H4, D1
    expect(rows[1]).toHaveTextContent("M1");
    expect(rows[1]).toHaveTextContent("100,000");
    expect(rows[3]).toHaveTextContent("H1");
    expect(rows[3]).toHaveTextContent("1,650");
    expect(rows[3]).toHaveTextContent("2024-01-01");
    expect(rows[3]).toHaveTextContent("2024-03-29");
    const asked = calls.find((c) => c.url.pathname === "/api/data/status");
    expect(asked?.url.searchParams.get("symbol")).toBe("EURUSD");
  });

  it("lists the sources of the stored days", async () => {
    mockApi(routes());
    renderAt(<App />, path);
    expect(await screen.findByText(/sources/i)).toBeInTheDocument();
    expect(screen.getByTestId("sources")).toHaveTextContent("dukascopy");
  });

  it("warns, listing the days that need a rebuild, and points to Rebuild bars", async () => {
    mockApi(routes(ctl.dataStatusNeedingRebuild));
    renderAt(<App />, path);
    const warning = await screen.findByRole("alert", { name: /days need a rebuild/i });
    expect(warning).toHaveTextContent("2024-02-05");
    expect(warning).toHaveTextContent("2024-02-06");
    expect(warning).toHaveTextContent(/Rebuild bars/);
    expect(warning.textContent).not.toMatch(/desk /);
  });

  it("shows no warning when every stored day has bars", async () => {
    mockApi(routes());
    renderAt(<App />, path);
    await screen.findByRole("table", { name: "Stored bars" });
    expect(screen.queryByRole("alert", { name: /days need a rebuild/i })).not.toBeInTheDocument();
  });

  it("says so when nothing is stored, and points to Fetch data", async () => {
    mockApi(routes(ctl.emptyDataStatus));
    renderAt(<App />, path);
    expect(await screen.findByText(/no data stored/i)).toBeInTheDocument();
    expect(screen.getByRole("region", { name: "Fetch data" })).toBeInTheDocument();
  });

  it("reloads the status for another symbol", async () => {
    const calls = mockApi(routes());
    renderAt(<App />, path);
    await screen.findByRole("table", { name: "Stored bars" });
    const symbol = screen.getByLabelText("Status for");
    await userEvent.clear(symbol);
    await userEvent.type(symbol, "GBPUSD");
    await waitFor(() => {
      const symbols = calls
        .filter((c) => c.url.pathname === "/api/data/status")
        .map((c) => c.url.searchParams.get("symbol"));
      expect(symbols).toContain("GBPUSD");
    });
  });

  it("starts a data_fetch job from the Fetch data form", async () => {
    const calls = mockApi(
      routes(ctl.dataStatus, {
        "POST /api/jobs": { body: ctl.job({ id: "f1", kind: "data_fetch", status: "queued" }) },
      }),
    );
    renderAt(<App />, path);
    const region = await screen.findByRole("region", { name: "Fetch data" });
    await userEvent.type(within(region).getByLabelText("Symbol"), "EURUSD");
    await userEvent.type(within(region).getByLabelText("Start"), "2024-01-01");
    await userEvent.type(within(region).getByLabelText("End"), "2024-01-31");
    await userEvent.click(within(region).getByRole("button", { name: "Start data fetch" }));
    await waitFor(() => {
      const post = calls.find((c) => c.method === "POST" && c.url.pathname === "/api/jobs");
      expect(post?.body).toEqual({
        kind: "data_fetch",
        params: { symbol: "EURUSD", start: "2024-01-01", end: "2024-01-31" },
      });
    });
  });

  it("starts a rebuild_bars job for the shown symbol from the Rebuild bars button", async () => {
    const calls = mockApi(
      routes(ctl.dataStatusNeedingRebuild, {
        "POST /api/jobs": { body: ctl.job({ id: "r1", kind: "rebuild_bars", status: "queued" }) },
      }),
    );
    renderAt(<App />, path);
    await userEvent.click(await screen.findByRole("button", { name: "Rebuild bars" }));
    await waitFor(() => {
      const post = calls.find((c) => c.method === "POST" && c.url.pathname === "/api/jobs");
      expect(post?.body).toEqual({ kind: "rebuild_bars", params: { symbol: "EURUSD" } });
    });
  });

  it("shows jobs with their progress, including a rebuild", async () => {
    const running = ctl.job({
      id: "r1",
      kind: "rebuild_bars",
      status: "running",
      progress: 0.5,
      log: ["EURUSD rebuilding 2024-01-01 to 2024-03-31"],
    });
    mockApi(routes(ctl.dataStatus, { "GET /api/jobs": { body: [running] } }));
    renderAt(<App />, path);
    expect(await screen.findByRole("progressbar", { name: /job r1/i })).toHaveAttribute("value", "0.5");
    expect(screen.getByText("Rebuild bars", { selector: "h3" })).toBeInTheDocument();
  });

  it("shows the result of a finished rebuild", async () => {
    const done = ctl.job({
      id: "r2",
      kind: "rebuild_bars",
      status: "done",
      result: { kind: "rebuild_bars", symbol: "EURUSD", start: "2024-01-01", end: "2024-03-29", days_rebuilt: 64 },
    });
    mockApi(routes(ctl.dataStatus, { "GET /api/jobs": { body: [done] } }));
    renderAt(<App />, path);
    expect(await screen.findByTestId("rebuild-result")).toHaveTextContent("64");
  });

  it("with sign-in on and no session, the start buttons are disabled", async () => {
    mockApi(routes(ctl.dataStatus, { "GET /api/session": { body: { active: false, csrf: null, required: true } } }));
    renderAt(<App />, path);
    expect(await screen.findByRole("button", { name: "Rebuild bars" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Start data fetch" })).toBeDisabled();
  });

  it("with sign-in on and a session, a job start carries the CSRF header", async () => {
    const calls = mockApi(
      routes(ctl.dataStatus, {
        ...withSession,
        "POST /api/jobs": { body: ctl.job({ id: "r1", kind: "rebuild_bars", status: "queued" }) },
      }),
    );
    renderAt(<App />, path);
    const button = await screen.findByRole("button", { name: "Rebuild bars" });
    await waitFor(() => {
      expect(button).toBeEnabled();
    });
    await userEvent.click(button);
    await waitFor(() => {
      const post = calls.find((c) => c.method === "POST" && c.url.pathname === "/api/jobs");
      expect(post?.headers.get("X-Desk-CSRF")).toBe("csrf-1");
    });
  });

  it("shows an error state", async () => {
    mockApi({ ...routes(), "GET /api/data/status": { status: 500, body: { detail: "store unreadable" } } });
    renderAt(<App />, path);
    expect(await screen.findByText(/store unreadable/)).toBeInTheDocument();
  });
});
