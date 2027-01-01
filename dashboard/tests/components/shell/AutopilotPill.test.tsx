import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { AutopilotPill } from "@/components/shell/AutopilotPill";
import { CryptoAutopilotCard } from "@/features/crypto/components/CryptoAutopilotCard";
import type { CryptoAutopilotDesks } from "@/types/crypto";
import * as fx from "@tests/support/fixtures";
import { mockApi, renderAt } from "@tests/support/mockApi";

describe("AutopilotPill", () => {
  it("shows both desks compactly", async () => {
    mockApi({
      "GET /api/crypto/autopilot": {
        body: { testnet: fx.cryptoAutopilotTestnetRunning, spot_paper: fx.cryptoAutopilotSpotStopped },
      },
    });
    renderAt(<AutopilotPill />, "/crypto");
    expect(await screen.findByTestId("autopilot-pill")).toHaveTextContent("Testnet: Running · Spot: Stopped");
  });

  const desksOf = (
    testnet: Partial<typeof fx.cryptoAutopilotTestnetStopped>,
    spot_paper: Partial<typeof fx.cryptoAutopilotSpotStopped>,
  ): CryptoAutopilotDesks => ({
    testnet: { ...fx.cryptoAutopilotTestnetStopped, ...testnet },
    spot_paper: { ...fx.cryptoAutopilotSpotStopped, ...spot_paper },
  });

  it.each([
    ["red when a desk is halted", desksOf({ state: "halted", halt_reason: "x" }, { state: "running" }), "red"],
    ["teal when a desk is running", desksOf({}, { state: "running" }), "teal"],
    ["grey otherwise", desksOf({}, {}), "gray"],
  ] as const)("is %s", async (_n, body, color) => {
    mockApi({ "GET /api/crypto/autopilot": { body } });
    renderAt(<AutopilotPill />, "/crypto");
    const pill = await screen.findByTestId("autopilot-pill");
    expect(pill.getAttribute("style") ?? "").toContain(`--mantine-color-${color}-`);
  });

  it("does not go red from a halt reason on a desk that is not halted", async () => {
    mockApi({ "GET /api/crypto/autopilot": { body: desksOf({ state: "stopped", halt_reason: "old" }, {}) } });
    renderAt(<AutopilotPill />, "/crypto");
    const pill = await screen.findByTestId("autopilot-pill");
    expect(pill.getAttribute("style") ?? "").toContain("--mantine-color-gray-");
  });

  it("puts the halt reason in the tooltip, both reasons when both desks are halted", async () => {
    mockApi({
      "GET /api/crypto/autopilot": {
        body: desksOf(
          { state: "halted", halt_reason: "3 errors in a row" },
          { state: "halted", halt_reason: "feed down" },
        ),
      },
    });
    renderAt(<AutopilotPill />, "/crypto");
    const pill = await screen.findByTestId("autopilot-pill");
    expect(pill).toHaveAttribute("title", expect.stringContaining("3 errors in a row"));
    expect(pill).toHaveAttribute("title", expect.stringContaining("feed down"));
  });

  it("follows a start and a stop from the card at once, not at its next poll", async () => {
    const user = userEvent.setup();
    let current: CryptoAutopilotDesks = fx.cryptoAutopilot;
    mockApi({
      "GET /api/crypto/autopilot": () => ({ body: current }),
      "GET /api/crypto/autopilot/catalogue": { body: fx.cryptoAutopilotCatalogue },
      "POST /api/crypto/autopilot/spot_paper/start": () => {
        current = { ...current, spot_paper: fx.cryptoAutopilotSpotRunning };
        return { body: fx.cryptoAutopilotSpotRunning };
      },
      "POST /api/crypto/autopilot/spot_paper/stop": () => {
        current = { ...current, spot_paper: fx.cryptoAutopilotSpotStopped };
        return { body: fx.cryptoAutopilotSpotStopped };
      },
    });
    renderAt(
      <>
        <AutopilotPill />
        <CryptoAutopilotCard hasSession={true} effectiveKilled={false} onCycle={vi.fn()} />
      </>,
      "/crypto",
    );
    const pill = await screen.findByTestId("autopilot-pill");
    expect(pill).toHaveTextContent("Testnet: Stopped · Spot: Stopped");

    const spot = within(await screen.findByTestId("autopilot-desk-spot_paper"));
    const start = spot.getByRole("button", { name: /^Start$/ });
    await waitFor(() => {
      expect(start).toBeEnabled();
    });
    await user.click(start);
    const dialog = within(await screen.findByRole("dialog"));
    await dialog.findByRole("checkbox", { name: /Mean Reversion A/ });
    await user.click(dialog.getByRole("button", { name: /Confirm start/i }));
    await waitFor(() => {
      expect(screen.getByTestId("autopilot-pill")).toHaveTextContent("Testnet: Stopped · Spot: Running");
    });

    await user.click(spot.getByRole("button", { name: /^Stop$/ }));
    await waitFor(() => {
      expect(screen.getByTestId("autopilot-pill")).toHaveTextContent("Testnet: Stopped · Spot: Stopped");
    });
  });
});
