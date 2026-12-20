import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { App } from "../App";
import * as fx from "../test/fixtures";
import { mockApi, renderAt, withoutSignIn, withSession, type Call } from "../test/mockApi";

const path = `/system?run=${encodeURIComponent(fx.RUN_ID)}`;
const routes = {
  "GET /api/runs": { body: [fx.run] },
  "GET /api/overview": { body: fx.overview },
  "GET /api/system": { body: fx.system },
};

describe("System page", () => {
  it("summarises the policy limits", async () => {
    mockApi(routes);
    renderAt(<App />, path);
    const policy = await screen.findByRole("region", { name: "Risk policy" });
    expect(policy).toHaveTextContent("EURUSD, GBPUSD");
    expect(policy).toHaveTextContent("Daily loss limit");
    expect(policy).toHaveTextContent("2%");
    expect(policy).toHaveTextContent("Max open trades");
  });

  it("shows the leverage cap as NOT SET prominently when it is not set", async () => {
    mockApi(routes);
    renderAt(<App />, path);
    const warning = await screen.findByTestId("leverage-cap");
    expect(warning).toHaveTextContent("NOT SET");
    expect(warning).toHaveAttribute("data-set", "false");
  });

  it("shows the leverage cap when set", async () => {
    mockApi({
      ...routes,
      "GET /api/system": {
        body: { ...fx.system, policy: { ...fx.system.policy, max_leverage: "30", leverage_set: true } },
      },
    });
    renderAt(<App />, path);
    const cap = await screen.findByTestId("leverage-cap");
    expect(cap).toHaveTextContent("30");
    expect(cap).not.toHaveTextContent("NOT SET");
  });

  it("shows a policy error instead of limits when the policy cannot be loaded", async () => {
    mockApi({
      ...routes,
      "GET /api/system": { body: { ...fx.system, policy: null, policy_error: "risk.yaml is invalid" } },
    });
    renderAt(<App />, path);
    expect(await screen.findByText(/risk\.yaml is invalid/)).toBeInTheDocument();
  });

  it("lists recent events, data freshness and the schema version", async () => {
    mockApi(routes);
    renderAt(<App />, path);
    const events = await screen.findByRole("table", { name: "Recent events" });
    expect(events).toHaveTextContent("order filled");
    expect(events).toHaveTextContent("EURUSD buy 10000");
    const fresh = screen.getByRole("table", { name: "Data freshness" });
    expect(fresh).toHaveTextContent("2024-01-05");
    expect(screen.getByTestId("schema-version")).toHaveTextContent("4");
  });

  it("shows empty states for events and freshness", async () => {
    mockApi({ ...routes, "GET /api/system": { body: { ...fx.system, events: [], freshness: [] } } });
    renderAt(<App />, path);
    expect(await screen.findByText(/no events yet/i)).toBeInTheDocument();
    expect(screen.getByText(/no stored bars/i)).toBeInTheDocument();
  });

  it("shows an error state", async () => {
    mockApi({ ...routes, "GET /api/system": { status: 500, body: { detail: "db gone" } } });
    renderAt(<App />, path);
    expect(await screen.findByText(/db gone/)).toBeInTheDocument();
  });
});

describe("Kill switch", () => {
  function killRoutes() {
    let engaged = false;
    let posted: Call | null = null;
    const state = () => ({ engaged, reason: engaged ? "dashboard: stop now" : null });
    return {
      routes: {
        ...routes,
        "GET /api/overview": () => ({ body: { ...fx.overview, kill_switch: state() } }),
        "GET /api/system": () => ({ body: { ...fx.system, kill_switch: state() } }),
        "POST /api/kill-switch": (call: Call) => {
          engaged = true;
          posted = call;
          return { body: state() };
        },
      },
      posted: () => posted,
    };
  }

  it("asks for a reason and confirmation before engaging", async () => {
    const k = killRoutes();
    const calls = mockApi(k.routes);
    renderAt(<App />, path);
    await userEvent.click(await screen.findByRole("button", { name: /engage kill switch/i }));
    const dialog = await screen.findByRole("dialog");
    expect(calls.some((c) => c.method === "POST")).toBe(false); // nothing sent yet
    await userEvent.type(within(dialog).getByLabelText("Reason"), "stop now");
    await userEvent.click(within(dialog).getByRole("button", { name: /confirm engage/i }));
    await waitFor(() => {
      expect(k.posted()?.body).toEqual({ reason: "stop now" });
    });
    expect(k.posted()?.url.searchParams.get("run")).toBe(fx.RUN_ID);
  });

  it("refreshes the state: the banner appears and the dialog closes", async () => {
    mockApi(killRoutes().routes);
    renderAt(<App />, path);
    await userEvent.click(await screen.findByRole("button", { name: /engage kill switch/i }));
    await userEvent.click(within(await screen.findByRole("dialog")).getByRole("button", { name: /confirm engage/i }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/kill switch engaged/i);
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(await screen.findByRole("button", { name: /clear kill switch/i })).toBeInTheDocument();
  });

  it("cancel sends nothing", async () => {
    const calls = mockApi(killRoutes().routes);
    renderAt(<App />, path);
    await userEvent.click(await screen.findByRole("button", { name: /engage kill switch/i }));
    await userEvent.click(within(await screen.findByRole("dialog")).getByRole("button", { name: /cancel/i }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(calls.some((c) => c.method === "POST")).toBe(false);
  });

  it("shows the error and keeps the dialog if engaging fails", async () => {
    mockApi({ ...routes, "POST /api/kill-switch": { status: 500, body: { detail: "flag not writable" } } });
    renderAt(<App />, path);
    await userEvent.click(await screen.findByRole("button", { name: /engage kill switch/i }));
    const dialog = await screen.findByRole("dialog");
    await userEvent.click(within(dialog).getByRole("button", { name: /confirm engage/i }));
    expect(await within(dialog).findByText(/flag not writable/)).toBeInTheDocument();
    expect(screen.getByRole("dialog")).toBeInTheDocument();
  });
});

describe("Clearing the kill switch", () => {
  const engagedState = { engaged: true, reason: "dashboard: stop now" };

  function clearRoutes(extra: Parameters<typeof mockApi>[0] = {}) {
    let engaged = true;
    let posted: Call | null = null;
    const state = () => ({ engaged, reason: engaged ? engagedState.reason : null });
    return {
      routes: {
        ...routes,
        ...withoutSignIn,
        "GET /api/overview": () => ({ body: { ...fx.overview, kill_switch: state() } }),
        "GET /api/system": () => ({ body: { ...fx.system, kill_switch: state() } }),
        "POST /api/kill-switch/clear": (call: Call) => {
          engaged = false;
          posted = call;
          return { body: state() };
        },
        ...extra,
      },
      posted: () => posted,
    };
  }

  it("shows no clear button while the switch is not engaged", async () => {
    mockApi({ ...routes, ...withoutSignIn });
    renderAt(<App />, path);
    await screen.findByRole("button", { name: /engage kill switch/i });
    expect(screen.queryByRole("button", { name: /clear kill switch/i })).not.toBeInTheDocument();
  });

  it("offers Clear kill switch while engaged, and no command to type in a terminal", async () => {
    mockApi(clearRoutes().routes);
    renderAt(<App />, path);
    expect(await screen.findByRole("button", { name: /clear kill switch/i })).toBeEnabled();
    expect(screen.queryByText(/desk kill/)).not.toBeInTheDocument();
    expect(screen.queryByText(/terminal/i)).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: /engage kill switch/i })).toBeDisabled();
  });

  it("needs the typed word CLEAR and a reason before it can be sent", async () => {
    const calls = mockApi(clearRoutes().routes);
    renderAt(<App />, path);
    await userEvent.click(await screen.findByRole("button", { name: /clear kill switch/i }));
    const dialog = await screen.findByRole("dialog");
    const confirm = within(dialog).getByRole("button", { name: /confirm clear/i });
    expect(confirm).toBeDisabled();
    await userEvent.type(within(dialog).getByLabelText(/type clear/i), "clear");
    await userEvent.type(within(dialog).getByLabelText("Reason"), "feed is back");
    expect(confirm).toBeDisabled(); // the word is case-sensitive
    await userEvent.clear(within(dialog).getByLabelText(/type clear/i));
    await userEvent.type(within(dialog).getByLabelText(/type clear/i), "CLEAR");
    await userEvent.clear(within(dialog).getByLabelText("Reason"));
    expect(confirm).toBeDisabled(); // and the reason may not be empty
    await userEvent.type(within(dialog).getByLabelText("Reason"), "   ");
    expect(confirm).toBeDisabled();
    expect(calls.some((c) => c.method === "POST")).toBe(false);
  });

  it("sends the confirmation and reason, then the banner goes and the dialog closes", async () => {
    const k = clearRoutes();
    mockApi(k.routes);
    renderAt(<App />, path);
    expect(await screen.findByRole("alert")).toHaveTextContent(/kill switch engaged/i);
    await userEvent.click(await screen.findByRole("button", { name: /clear kill switch/i }));
    const dialog = await screen.findByRole("dialog");
    await userEvent.type(within(dialog).getByLabelText(/type clear/i), "CLEAR");
    await userEvent.type(within(dialog).getByLabelText("Reason"), "feed is back");
    await userEvent.click(within(dialog).getByRole("button", { name: /confirm clear/i }));
    await waitFor(() => {
      expect(k.posted()?.body).toEqual({ confirmation: "CLEAR", reason: "feed is back" });
    });
    expect(k.posted()?.url.searchParams.get("run")).toBe(fx.RUN_ID);
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    });
    await waitFor(() => {
      expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    });
    expect(screen.queryByRole("button", { name: /clear kill switch/i })).not.toBeInTheDocument();
  });

  it("cancel sends nothing", async () => {
    const calls = mockApi(clearRoutes().routes);
    renderAt(<App />, path);
    await userEvent.click(await screen.findByRole("button", { name: /clear kill switch/i }));
    await userEvent.click(within(await screen.findByRole("dialog")).getByRole("button", { name: /cancel/i }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(calls.some((c) => c.method === "POST")).toBe(false);
  });

  it("shows the error and keeps the dialog if clearing fails", async () => {
    mockApi(
      clearRoutes({ "POST /api/kill-switch/clear": { status: 500, body: { detail: "flag not removable" } } }).routes,
    );
    renderAt(<App />, path);
    await userEvent.click(await screen.findByRole("button", { name: /clear kill switch/i }));
    const dialog = await screen.findByRole("dialog");
    await userEvent.type(within(dialog).getByLabelText(/type clear/i), "CLEAR");
    await userEvent.type(within(dialog).getByLabelText("Reason"), "ok");
    await userEvent.click(within(dialog).getByRole("button", { name: /confirm clear/i }));
    expect(await within(dialog).findByText(/flag not removable/)).toBeInTheDocument();
  });

  it("with sign-in on and no session, the clear button is disabled", async () => {
    mockApi({
      ...clearRoutes().routes,
      "GET /api/session": { body: { active: false, csrf: null, required: true } },
    });
    renderAt(<App />, path);
    expect(await screen.findByRole("button", { name: /clear kill switch/i })).toBeDisabled();
  });

  it("with sign-in on and a session, the clear request carries the CSRF header", async () => {
    const k = clearRoutes({ ...withSession });
    mockApi(k.routes);
    renderAt(<App />, path);
    await userEvent.click(await screen.findByRole("button", { name: /clear kill switch/i }));
    const dialog = await screen.findByRole("dialog");
    await userEvent.type(within(dialog).getByLabelText(/type clear/i), "CLEAR");
    await userEvent.type(within(dialog).getByLabelText("Reason"), "ok");
    await userEvent.click(within(dialog).getByRole("button", { name: /confirm clear/i }));
    await waitFor(() => {
      expect(k.posted()?.headers.get("X-Desk-CSRF")).toBe("csrf-1");
    });
  });
});
