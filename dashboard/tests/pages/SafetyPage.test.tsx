import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeAll, describe, expect, it } from "vitest";
import { App } from "@/App";
import * as fx from "@tests/support/fixtures";
import { mockApi, renderAt } from "@tests/support/mockApi";
import { preloadPages } from "@tests/support/preloadPages";
import { baseRoutes } from "@tests/support/routes";

beforeAll(async () => {
  await preloadPages();
}, 60_000);

describe("SafetyPage — split market kill switches", () => {
  it("renders Kill Forex, Kill Crypto, Kill All and notes that Kill All overrides both", async () => {
    mockApi(
      baseRoutes({
        "GET /api/crypto/status": { body: fx.cryptoStatus },
      }),
    );
    renderAt(<App />, "/safety");

    const card = await screen.findByTestId("market-kill-switches");
    expect(within(card).getByText("Kill Forex")).toBeInTheDocument();
    expect(within(card).getByTestId("kill-crypto-card")).toBeInTheDocument();
    expect(within(card).getByTestId("kill-all-card")).toBeInTheDocument();
    expect(card).toHaveTextContent(/Kill All overrides both Forex and Crypto/i);
  });

  it("stops crypto in one click via POST /api/crypto/kill-switch", async () => {
    const user = userEvent.setup();
    const calls = mockApi(
      baseRoutes({
        "GET /api/crypto/status": { body: fx.cryptoStatus },
        "POST /api/crypto/kill-switch": {
          body: { engaged: true, reason: "engaged from the dashboard" },
        },
      }),
    );
    renderAt(<App />, "/safety");

    const cryptoCard = await screen.findByTestId("kill-crypto-card");
    await user.click(within(cryptoCard).getByRole("button", { name: "Stop Crypto" }));

    await waitFor(() => {
      expect(
        calls.some((c) => c.method === "POST" && c.url.pathname === "/api/crypto/kill-switch"),
      ).toBe(true);
    });
  });

  it("resumes crypto only after typing CLEAR and a reason, rejecting wrong confirmation", async () => {
    const user = userEvent.setup();
    const calls = mockApi(
      baseRoutes({
        "GET /api/crypto/status": {
          body: {
            ...fx.cryptoStatus,
            kill_switch: { engaged: true, reason: "funding spike" },
            effective_killed: true,
          },
        },
        "POST /api/crypto/kill-switch/clear": {
          body: { engaged: false, reason: null },
        },
      }),
    );
    renderAt(<App />, "/safety");

    const cryptoCard = await screen.findByTestId("kill-crypto-card");
    await user.click(within(cryptoCard).getByRole("button", { name: "Resume Crypto" }));

    const dialog = await screen.findByRole("dialog");
    const confirmBtn = within(dialog).getByRole("button", { name: /Confirm resume/i });
    expect(confirmBtn).toBeDisabled();

    const confirmInput = within(dialog).getByLabelText(/Type CLEAR to confirm/i);
    const reasonInput = within(dialog).getByLabelText(/Reason/i);

    await user.type(confirmInput, "clear");
    await user.type(reasonInput, "funding normalized");
    expect(confirmBtn).toBeDisabled();

    await user.clear(confirmInput);
    await user.type(confirmInput, "CLEAR");
    expect(confirmBtn).toBeEnabled();

    await user.click(confirmBtn);
    await waitFor(() => {
      const clearCall = calls.find(
        (c) => c.method === "POST" && c.url.pathname === "/api/crypto/kill-switch/clear",
      );
      expect(clearCall).toBeDefined();
      expect(clearCall?.body).toEqual({
        confirmation: "CLEAR",
        reason: "funding normalized",
      });
    });
  });

  it("stops all markets in one click via POST /api/kill-switch/global", async () => {
    const user = userEvent.setup();
    const calls = mockApi(
      baseRoutes({
        "GET /api/crypto/status": { body: fx.cryptoStatus },
        "POST /api/kill-switch/global": {
          body: { engaged: true, reason: "engaged from the dashboard" },
        },
      }),
    );
    renderAt(<App />, "/safety");

    const allCard = await screen.findByTestId("kill-all-card");
    await user.click(within(allCard).getByRole("button", { name: "Stop All Markets" }));

    await waitFor(() => {
      expect(
        calls.some((c) => c.method === "POST" && c.url.pathname === "/api/kill-switch/global"),
      ).toBe(true);
    });
  });

  it("resumes all markets only after typing CLEAR and a reason", async () => {
    const user = userEvent.setup();
    const calls = mockApi(
      baseRoutes({
        "GET /api/crypto/status": {
          body: {
            ...fx.cryptoStatus,
            global_kill_switch: { engaged: true, reason: "emergency" },
            effective_killed: true,
          },
        },
        "POST /api/kill-switch/global/clear": {
          body: { engaged: false, reason: null },
        },
      }),
    );
    renderAt(<App />, "/safety");

    const allCard = await screen.findByTestId("kill-all-card");
    await user.click(within(allCard).getByRole("button", { name: "Resume All" }));

    const dialog = await screen.findByRole("dialog");
    const confirmBtn = within(dialog).getByRole("button", { name: /Confirm resume/i });
    expect(confirmBtn).toBeDisabled();

    await user.type(within(dialog).getByLabelText(/Type CLEAR to confirm/i), "CLEAR");
    await user.type(within(dialog).getByLabelText(/Reason/i), "all systems checked");
    expect(confirmBtn).toBeEnabled();

    await user.click(confirmBtn);
    await waitFor(() => {
      const clearCall = calls.find(
        (c) => c.method === "POST" && c.url.pathname === "/api/kill-switch/global/clear",
      );
      expect(clearCall).toBeDefined();
      expect(clearCall?.body).toEqual({
        confirmation: "CLEAR",
        reason: "all systems checked",
      });
    });
  });

  it("keeps confirm disabled when reason is whitespace-only in Resume Crypto modal", async () => {
    const user = userEvent.setup();
    mockApi(
      baseRoutes({
        "GET /api/crypto/status": {
          body: {
            ...fx.cryptoStatus,
            kill_switch: { engaged: true, reason: "paused" },
            effective_killed: true,
          },
        },
      }),
    );
    renderAt(<App />, "/safety");

    const cryptoCard = await screen.findByTestId("kill-crypto-card");
    await user.click(within(cryptoCard).getByRole("button", { name: "Resume Crypto" }));

    const dialog = await screen.findByRole("dialog");
    await user.type(within(dialog).getByLabelText(/Type CLEAR to confirm/i), "CLEAR");
    await user.type(within(dialog).getByLabelText(/Reason/i), "     ");

    expect(within(dialog).getByRole("button", { name: /Confirm resume/i })).toBeDisabled();
  });

  it("disables Resume buttons in view-only mode while keeping one-click Stop enabled", async () => {
    mockApi(
      baseRoutes({
        "GET /api/session": {
          body: { active: false, csrf: null, required: true },
        },
        "GET /api/crypto/status": {
          body: {
            ...fx.cryptoStatus,
            kill_switch: { engaged: true, reason: "paused" },
            global_kill_switch: { engaged: false, reason: null },
            effective_killed: true,
          },
        },
      }),
    );
    renderAt(<App />, "/safety");

    const cryptoCard = await screen.findByTestId("kill-crypto-card");
    expect(within(cryptoCard).getByRole("button", { name: "Resume Crypto" })).toBeDisabled();

    const allCard = await screen.findByTestId("kill-all-card");
    expect(within(allCard).getByRole("button", { name: "Stop All Markets" })).toBeEnabled();
  });
});
