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
