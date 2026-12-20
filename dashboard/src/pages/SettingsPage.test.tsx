import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { App } from "../App";
import type { AuditEntry, RiskSettingsView } from "../api/types";
import * as ctl from "../test/controlFixtures";
import * as fx from "../test/fixtures";
import { mockApi, renderAt, SESSION_CSRF, withSession } from "../test/mockApi";

const path = `/settings?run=${encodeURIComponent(fx.RUN_ID)}`;

const audit: AuditEntry[] = [
  {
    time: "2024-02-01T09:00:00+00:00",
    event: "risk_policy_saved",
    confirmation: "CONFIRM",
    increases_risk: false,
    backup: "config/backups/risk-20240201T090000Z.yaml",
    changes: [
      { field: "per_trade.risk_pct", label: "Risk per trade (%)", old: "0.6", new: "0.5", increases_risk: false },
    ],
  },
];

function routes(extra: Parameters<typeof mockApi>[0] = {}) {
  return {
    "GET /api/runs": { body: [fx.run] },
    "GET /api/overview": { body: fx.overview },
    "GET /api/settings/risk": { body: ctl.riskSettings },
    "GET /api/settings/risk/audit": { body: audit },
    ...withSession,
    ...extra,
  };
}

async function loaded() {
  const input = await screen.findByLabelText("Max open trades");
  await waitFor(() => {
    expect(input).toBeEnabled();
  });
  return input;
}

describe("Settings: risk page", () => {
  it("shows the current values by kind", async () => {
    mockApi(routes());
    renderAt(<App />, path);
    expect(await screen.findByLabelText("Risk per trade (%)")).toHaveValue("0.5");
    expect(screen.getByLabelText("Max open trades")).toHaveValue(3);
    expect(screen.getByLabelText("Leverage cap")).toHaveValue(30);
    expect(screen.getByLabelText("Blackout impact")).toHaveValue("high");
    const pairs = screen.getByRole("group", { name: "Allowed pairs" });
    expect(within(pairs).getByLabelText("EURUSD")).toBeChecked();
    expect(within(pairs).getByLabelText("GBPUSD")).not.toBeChecked();
  });

  it("shows a frozen field read-only with its note", async () => {
    mockApi(routes());
    renderAt(<App />, path);
    const row = await screen.findByTestId("frozen-account_mode");
    expect(row).toHaveTextContent("Account mode");
    expect(row).toHaveTextContent("demo");
    expect(row).toHaveTextContent("Live trading: edit config/risk.yaml by hand");
    expect(within(row).queryByRole("textbox")).not.toBeInTheDocument();
    expect(within(row).queryByRole("combobox")).not.toBeInTheDocument();
  });

  it("calls for a leverage cap at the top when none is set", async () => {
    const unset: RiskSettingsView = {
      ...ctl.riskSettings,
      fields: ctl.riskFields.map((f) => (f.path === "leverage.max_leverage" ? { ...f, value: null } : f)),
    };
    mockApi(routes({ "GET /api/settings/risk": { body: unset } }));
    renderAt(<App />, path);
    expect(
      await screen.findByText("Set a leverage cap: no trade is allowed until you do"),
    ).toBeInTheDocument();
  });

  it("has no leverage call to action when a cap is set", async () => {
    mockApi(routes());
    renderAt(<App />, path);
    await screen.findByLabelText("Leverage cap");
    expect(screen.queryByText(/set a leverage cap/i)).not.toBeInTheDocument();
  });

  it("previews only the changed fields, with the CSRF header, and flags increases in red", async () => {
    const calls = mockApi(routes({ "POST /api/settings/risk/preview": { body: ctl.riskPreviewUp } }));
    renderAt(<App />, path);
    const input = await loaded();
    await userEvent.clear(input);
    await userEvent.type(input, "5");
    await userEvent.click(screen.getByRole("button", { name: "Preview" }));
    const table = await screen.findByRole("table", { name: "Changes" });
    const post = calls.find((c) => c.url.pathname === "/api/settings/risk/preview");
    expect(post?.body).toEqual({ changes: { "exposure.max_open_trades": 5 } });
    expect(post?.headers.get("X-Desk-CSRF")).toBe(SESSION_CSRF);
    expect(screen.getByRole("alert", { name: "Risk increase" })).toHaveTextContent(
      "These changes INCREASE risk",
    );
    const up = within(table).getByRole("row", { name: /Max open trades/ });
    expect(up).toHaveClass("increase");
    expect(up).toHaveTextContent("3");
    expect(up).toHaveTextContent("5");
    expect(within(table).getByRole("row", { name: /Risk per trade/ })).not.toHaveClass("increase");
  });

  it("shows no increase banner for a change that lowers risk", async () => {
    mockApi(routes({ "POST /api/settings/risk/preview": { body: ctl.riskPreviewDown } }));
    renderAt(<App />, path);
    await loaded();
    const risk = screen.getByLabelText("Risk per trade (%)");
    await userEvent.clear(risk);
    await userEvent.type(risk, "0.3");
    await userEvent.click(screen.getByRole("button", { name: "Preview" }));
    await screen.findByRole("table", { name: "Changes" });
    expect(screen.queryByText(/INCREASE risk/)).not.toBeInTheDocument();
  });

  it("has Preview disabled until something changes", async () => {
    mockApi(routes());
    renderAt(<App />, path);
    await loaded();
    expect(screen.getByRole("button", { name: "Preview" })).toBeDisabled();
  });

  it("saves only after the exact confirmation is typed, then shows the backup path", async () => {
    const calls = mockApi(
      routes({
        "POST /api/settings/risk/preview": { body: ctl.riskPreviewUp },
        "POST /api/settings/risk": {
          body: {
            changes: ctl.riskPreviewUp.changes,
            increases_risk: true,
            backup: "config/backups/risk-20240202T100000Z.yaml",
            saved_at: "2024-02-02T10:00:00+00:00",
            fields: ctl.riskFields,
          },
        },
      }),
    );
    renderAt(<App />, path);
    const input = await loaded();
    await userEvent.clear(input);
    await userEvent.type(input, "5");
    await userEvent.click(screen.getByRole("button", { name: "Preview" }));
    const save = await screen.findByRole("button", { name: "Save" });
    expect(save).toBeDisabled();
    const confirm = screen.getByLabelText(/type INCREASE RISK to confirm/i);
    await userEvent.type(confirm, "increase risk");
    expect(save).toBeDisabled();
    await userEvent.clear(confirm);
    await userEvent.type(confirm, "INCREASE RISK");
    expect(save).toBeEnabled();
    await userEvent.click(save);
    expect(await screen.findByText("config/backups/risk-20240202T100000Z.yaml")).toBeInTheDocument();
    const post = calls.find(
      (c) => c.method === "POST" && c.url.pathname === "/api/settings/risk",
    );
    expect(post?.body).toEqual({
      changes: { "exposure.max_open_trades": 5 },
      confirmation: "INCREASE RISK",
    });
    expect(post?.headers.get("X-Desk-CSRF")).toBe(SESSION_CSRF);
  });

  it("asks for CONFIRM when risk does not increase", async () => {
    mockApi(routes({ "POST /api/settings/risk/preview": { body: ctl.riskPreviewDown } }));
    renderAt(<App />, path);
    await loaded();
    const risk = screen.getByLabelText("Risk per trade (%)");
    await userEvent.clear(risk);
    await userEvent.type(risk, "0.3");
    await userEvent.click(screen.getByRole("button", { name: "Preview" }));
    expect(await screen.findByLabelText(/type CONFIRM to confirm/i)).toBeInTheDocument();
  });

  it("shows a refused save inline", async () => {
    mockApi(
      routes({
        "POST /api/settings/risk/preview": { body: ctl.riskPreviewDown },
        "POST /api/settings/risk": { status: 422, body: { detail: "risk_pct above max_risk_pct" } },
      }),
    );
    renderAt(<App />, path);
    await loaded();
    const risk = screen.getByLabelText("Risk per trade (%)");
    await userEvent.clear(risk);
    await userEvent.type(risk, "0.3");
    await userEvent.click(screen.getByRole("button", { name: "Preview" }));
    await userEvent.type(await screen.findByLabelText(/type CONFIRM to confirm/i), "CONFIRM");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText(/risk_pct above max_risk_pct/)).toBeInTheDocument();
  });

  it("drops a stale preview when the form changes again", async () => {
    mockApi(routes({ "POST /api/settings/risk/preview": { body: ctl.riskPreviewDown } }));
    renderAt(<App />, path);
    await loaded();
    const risk = screen.getByLabelText("Risk per trade (%)");
    await userEvent.clear(risk);
    await userEvent.type(risk, "0.3");
    await userEvent.click(screen.getByRole("button", { name: "Preview" }));
    await screen.findByRole("table", { name: "Changes" });
    await userEvent.type(risk, "1");
    expect(screen.queryByRole("table", { name: "Changes" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Save" })).not.toBeInTheDocument();
  });

  it("lists the audit log", async () => {
    mockApi(routes());
    renderAt(<App />, path);
    const log = await screen.findByRole("region", { name: "Audit log" });
    expect(await within(log).findByText("config/backups/risk-20240201T090000Z.yaml")).toBeInTheDocument();
    expect(log).toHaveTextContent("Risk per trade (%)");
    expect(log).toHaveTextContent("CONFIRM");
  });

  it("disables the form without a session", async () => {
    mockApi(routes({ "GET /api/session": { body: { active: false, csrf: null, required: true } } }));
    renderAt(<App />, path);
    const input = await screen.findByLabelText("Max open trades");
    await waitFor(() => {
      expect(input).toBeDisabled();
    });
    expect(screen.getAllByText(/sign-in link/i)).not.toHaveLength(0);
  });

  it("explains an invalid risk file", async () => {
    mockApi(
      routes({
        "GET /api/settings/risk": {
          body: { valid: false, error: "bad yaml", fields: [], available_pairs: [] },
        },
      }),
    );
    renderAt(<App />, path);
    expect(await screen.findByRole("alert")).toHaveTextContent("bad yaml");
  });
});
