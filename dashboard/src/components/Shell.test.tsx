import { act, screen, within } from "@testing-library/react";
import { afterEach, vi } from "vitest";
import { App } from "../App";
import * as ctl from "../test/controlFixtures";
import * as fx from "../test/fixtures";
import { mockApi, renderAt, withSession } from "../test/mockApi";

afterEach(() => {
  vi.useRealTimers();
});

const base = {
  "GET /api/runs": { body: [fx.run] },
  "GET /api/overview": { body: fx.overview },
  "GET /api/equity": { body: fx.equity },
  "GET /api/decisions": { body: fx.emptyDecisions },
  "GET /api/trades": { body: fx.noTrades },
  "GET /api/system": { body: fx.system },
  "GET /api/journal": { body: [] },
  "GET /api/strategies": { body: ctl.strategies },
  "GET /api/jobs": { body: [] },
  "GET /api/data/status": { body: ctl.dataStatus },
  "GET /api/settings/risk": { body: ctl.riskSettings },
  "GET /api/settings/risk/audit": { body: [] },
  ...withSession,
};

const PAGES = ["/", "/decisions", "/journal", "/system", "/run", "/data", "/jobs", "/strategies", "/settings"];
const at = (page: string) => `${page}?run=${encodeURIComponent(fx.RUN_ID)}`;

describe("auto-refresh", () => {
  it("reloads the overview every 5 s without blanking the page", async () => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    let engaged = false;
    const calls = mockApi({
      ...base,
      "GET /api/overview": () => ({
        body: { ...fx.overview, kill_switch: { engaged, reason: engaged ? "from the terminal" : null } },
      }),
    });
    renderAt(<App />, at("/"));
    const overviews = () => calls.filter((c) => c.url.pathname === "/api/overview").length;
    await act(() => vi.advanceTimersByTimeAsync(0));
    expect(overviews()).toBe(1);
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    engaged = true;
    await act(() => vi.advanceTimersByTimeAsync(4000));
    expect(overviews()).toBe(1);
    await act(() => vi.advanceTimersByTimeAsync(1100));
    expect(overviews()).toBe(2);
    // The banner appears, and the page was never replaced by "Loading".
    expect(screen.getByRole("alert")).toHaveTextContent("from the terminal");
    expect(screen.queryByText("Loading…")).not.toBeInTheDocument();
  });

  it("keeps showing the last overview when a refresh fails, and tries again", async () => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    let fail = false;
    const calls = mockApi({
      ...base,
      "GET /api/overview": () => (fail ? { status: 500, body: { detail: "boom" } } : { body: fx.overview }),
    });
    renderAt(<App />, at("/"));
    await act(() => vi.advanceTimersByTimeAsync(0));
    fail = true;
    await act(() => vi.advanceTimersByTimeAsync(5100));
    expect(screen.getByTestId("balance")).toBeInTheDocument();
    await act(() => vi.advanceTimersByTimeAsync(5100));
    expect(calls.filter((c) => c.url.pathname === "/api/overview")).toHaveLength(3);
  });
});

describe("run selector", () => {
  it("picks up a run that did not exist when the page loaded", async () => {
    const created = { ...fx.run, id: "replay:acct-9", label: "acct-9" };
    let asked = 0;
    mockApi({
      ...base,
      "GET /api/runs": () => {
        asked += 1;
        return { body: asked === 1 ? [fx.run] : [created, fx.run] };
      },
    });
    // As "Open run" does: the URL names a run the first list did not know.
    renderAt(<App />, `/?run=${encodeURIComponent(created.id)}`);
    await vi.waitFor(() => {
      expect(screen.getByLabelText("Run")).toHaveValue(created.id);
    });
    expect(asked).toBe(2);
  });
});

describe("Data page in the navigation", () => {
  it("has a Data link, and the page opens on a fresh desk with no run", async () => {
    mockApi({ ...base, "GET /api/runs": { body: [] } });
    renderAt(<App />, "/data");
    expect(await screen.findByRole("heading", { name: "Data" })).toBeInTheDocument();
    expect(within(screen.getByRole("navigation")).getByRole("link", { name: "Data" })).toBeInTheDocument();
  });
});

describe("control pages without any run", () => {
  it("still opens Run, Jobs, Strategies and Settings on a fresh desk", async () => {
    mockApi({ ...base, "GET /api/runs": { body: [] } });
    renderAt(<App />, "/run");
    expect(await screen.findByRole("region", { name: "Fetch data" })).toBeInTheDocument();
    expect(within(screen.getByRole("navigation")).getByRole("link", { name: "Jobs" })).toBeInTheDocument();
  });

  it("still explains the empty desk on the run pages", async () => {
    mockApi({ ...base, "GET /api/runs": { body: [] } });
    renderAt(<App />, "/");
    expect(await screen.findByText(/no runs yet/i)).toBeInTheDocument();
  });
});

describe("what the dashboard must never offer", () => {
  it("has no control that clears or resets the kill switch while it is not engaged", async () => {
    mockApi(base);
    for (const page of PAGES) {
      const { unmount } = renderAt(<App />, at(page));
      await screen.findByTestId("mode-badge");
      await screen.findByRole("navigation");
      const controls = [
        ...screen.queryAllByRole("button"),
        ...screen.queryAllByRole("link"),
        ...screen.queryAllByRole("checkbox"),
        ...screen.queryAllByRole("switch"),
      ];
      for (const control of controls) {
        const name = control.textContent;
        expect(name, `${page}: ${name}`).not.toMatch(/\b(disengage|release|resume|re-?enable)\b/i);
        if (/kill/i.test(name)) expect(name, `${page}: ${name}`).toBe("Engage kill switch");
      }
      unmount();
    }
  });

  it("has no DEMO/LIVE switch on any page, and the risk page shows the mode read-only", async () => {
    mockApi(base);
    for (const page of PAGES) {
      const { unmount } = renderAt(<App />, at(page));
      await screen.findByTestId("mode-badge");
      await screen.findByRole("navigation");
      const inputs = [
        ...screen.queryAllByRole("button"),
        ...screen.queryAllByRole("combobox"),
        ...screen.queryAllByRole("radio"),
        ...screen.queryAllByRole("checkbox"),
        ...screen.queryAllByRole("switch"),
        ...screen.queryAllByRole("textbox"),
      ];
      for (const input of inputs) {
        const label = [
          input.textContent,
          input.getAttribute("aria-label"),
          input.getAttribute("name"),
          ...Array.from((input as HTMLInputElement).labels ?? []).map((l) => l.textContent),
        ].join(" ");
        expect(label, `${page}: ${label}`).not.toMatch(/\b(demo|live|account.?mode)\b/i);
      }
      unmount();
    }
  });
});
