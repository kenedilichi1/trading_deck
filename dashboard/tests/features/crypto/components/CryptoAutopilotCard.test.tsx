import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { CryptoAutopilotCard } from "@/features/crypto/components/CryptoAutopilotCard";
import * as fx from "@tests/support/fixtures";
import { mockApi, renderAt } from "@tests/support/mockApi";

function card(props: Partial<Parameters<typeof CryptoAutopilotCard>[0]> = {}) {
  return (
    <CryptoAutopilotCard
      hasSession={true}
      effectiveKilled={false}
      onCycle={vi.fn()}
      activeIntervalMs={20}
      idleIntervalMs={20}
      {...props}
    />
  );
}

async function openModal(user: ReturnType<typeof userEvent.setup>) {
  const start = await screen.findByRole("button", { name: /Start crypto desk/i });
  await waitFor(() => {
    expect(start).toBeEnabled();
  });
  await user.click(start);
  return await screen.findByRole("dialog");
}

describe("CryptoAutopilotCard", () => {
  it("opens the confirmation modal with both switches on and a safety summary", async () => {
    const user = userEvent.setup();
    mockApi({ "GET /api/crypto/autopilot": { body: fx.cryptoAutopilot } });
    renderAt(card(), "/crypto");
    const dialog = await openModal(user);
    expect(within(dialog).getByRole("switch", { name: /Run Gate.io Testnet \(Futures\)/ })).toBeChecked();
    expect(within(dialog).getByRole("switch", { name: /Run Spot Paper \(\$20\)/ })).toBeChecked();
    expect(dialog).toHaveTextContent(/never live/i);
    expect(dialog).toHaveTextContent(/stop-loss/i);
  });

  it("disables confirm when both switches are off", async () => {
    const user = userEvent.setup();
    mockApi({ "GET /api/crypto/autopilot": { body: fx.cryptoAutopilot } });
    renderAt(card(), "/crypto");
    const dialog = await openModal(user);
    await user.click(within(dialog).getByRole("switch", { name: /Testnet/ }));
    await user.click(within(dialog).getByRole("switch", { name: /Spot Paper/ }));
    expect(within(dialog).getByRole("button", { name: /Confirm start/i })).toBeDisabled();
  });

  it("sends the chosen toggles on start", async () => {
    const user = userEvent.setup();
    const calls = mockApi({
      "GET /api/crypto/autopilot": { body: fx.cryptoAutopilot },
      "POST /api/crypto/autopilot/start": {
        body: { ...fx.cryptoAutopilotRunning, config: { ...fx.cryptoAutopilot.config, enable_testnet: false } },
      },
    });
    renderAt(card(), "/crypto");
    const dialog = await openModal(user);
    await user.click(within(dialog).getByRole("switch", { name: /Testnet/ }));
    await user.click(within(dialog).getByRole("button", { name: /Confirm start/i }));
    await waitFor(() => {
      expect(calls.find((c) => c.method === "POST")?.body).toEqual({
        enable_testnet: false,
        enable_spot_paper: true,
      });
    });
  });

  it("shows the backend detail when start is refused", async () => {
    const user = userEvent.setup();
    mockApi({
      "GET /api/crypto/autopilot": { body: fx.cryptoAutopilot },
      "POST /api/crypto/autopilot/start": {
        status: 409,
        body: { detail: "The crypto kill switch is engaged. Use Safety → Resume Crypto, then start again." },
      },
    });
    renderAt(card(), "/crypto");
    const dialog = await openModal(user);
    await user.click(within(dialog).getByRole("button", { name: /Confirm start/i }));
    expect(await screen.findByText(/Use Safety → Resume Crypto, then start again/)).toBeInTheDocument();
  });

  it("pauses through the stop endpoint while running", async () => {
    const user = userEvent.setup();
    const calls = mockApi({
      "GET /api/crypto/autopilot": { body: fx.cryptoAutopilotRunning },
      "POST /api/crypto/autopilot/stop": { body: fx.cryptoAutopilot },
    });
    renderAt(card(), "/crypto");
    await user.click(await screen.findByRole("button", { name: /Pause autopilot/i }));
    await waitFor(() => {
      expect(calls.some((c) => c.method === "POST" && c.url.pathname.endsWith("/autopilot/stop"))).toBe(true);
    });
  });

  it("disables start and points to Safety while killed", async () => {
    mockApi({ "GET /api/crypto/autopilot": { body: fx.cryptoAutopilot } });
    renderAt(card({ effectiveKilled: true }), "/crypto");
    const start = await screen.findByRole("button", { name: /Start crypto desk/i });
    expect(start).toBeDisabled();
    expect(screen.getByText(/Safety → Resume Crypto/)).toBeInTheDocument();
  });

  it("shows state, counters, lanes by group, and halt and error banners", async () => {
    mockApi({
      "GET /api/crypto/autopilot": {
        body: { ...fx.cryptoAutopilotRunning, state: "halted", halt_reason: "3 errors in a row", last_error: "boom" },
      },
    });
    renderAt(card(), "/crypto");
    expect(await screen.findByTestId("autopilot-state")).toHaveTextContent("Halted");
    expect(screen.getByText(/3 errors in a row/)).toBeInTheDocument();
    expect(screen.getByText(/boom/)).toBeInTheDocument();
    expect(screen.getByText("Testnet")).toBeInTheDocument();
    expect(screen.getByText("Spot Paper")).toBeInTheDocument();
    expect(screen.getByTestId("autopilot-cycles")).toHaveTextContent("2");
  });

  it("fires onCycle when cycles_completed advances, not on the first load", async () => {
    const onCycle = vi.fn();
    let n = 2;
    mockApi({
      "GET /api/crypto/autopilot": () => ({
        body: { ...fx.cryptoAutopilotRunning, cycles_completed: n },
      }),
    });
    renderAt(card({ onCycle }), "/crypto");
    await screen.findByTestId("autopilot-cycles");
    expect(onCycle).not.toHaveBeenCalled();
    n = 3;
    await waitFor(() => {
      expect(onCycle).toHaveBeenCalledTimes(1);
    });
  });

  it("stops polling when unmounted", async () => {
    const calls = mockApi({ "GET /api/crypto/autopilot": { body: fx.cryptoAutopilotRunning } });
    const view = renderAt(card(), "/crypto");
    await screen.findByTestId("autopilot-cycles");
    view.unmount();
    const after = calls.length;
    await new Promise((r) => setTimeout(r, 100));
    expect(calls.length).toBe(after);
  });
});
