import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { AutopilotPill } from "@/components/shell/AutopilotPill";
import { CryptoAutopilotCard } from "@/features/crypto/components/CryptoAutopilotCard";
import * as fx from "@tests/support/fixtures";
import { mockApi, renderAt } from "@tests/support/mockApi";

describe("AutopilotPill", () => {
  it("shows the autopilot state", async () => {
    mockApi({ "GET /api/crypto/autopilot": { body: fx.cryptoAutopilotRunning } });
    renderAt(<AutopilotPill />, "/crypto");
    expect(await screen.findByTestId("autopilot-pill")).toHaveTextContent("Autopilot: Running");
  });

  it("follows a start and a stop from the card at once, not at its next poll", async () => {
    const user = userEvent.setup();
    let current = fx.cryptoAutopilot;
    mockApi({
      "GET /api/crypto/autopilot": () => ({ body: current }),
      "POST /api/crypto/autopilot/start": () => {
        current = fx.cryptoAutopilotRunning;
        return { body: current };
      },
      "POST /api/crypto/autopilot/stop": () => {
        current = fx.cryptoAutopilot;
        return { body: current };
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
    expect(pill).toHaveTextContent("Autopilot: Stopped");

    const start = await screen.findByRole("button", { name: /Start crypto desk/i });
    await waitFor(() => {
      expect(start).toBeEnabled();
    });
    await user.click(start);
    const dialog = await screen.findByRole("dialog");
    await user.click(within(dialog).getByRole("button", { name: /Confirm start/i }));
    await waitFor(() => {
      expect(screen.getByTestId("autopilot-pill")).toHaveTextContent("Autopilot: Running");
    });

    await user.click(await screen.findByRole("button", { name: /Pause autopilot/i }));
    await waitFor(() => {
      expect(screen.getByTestId("autopilot-pill")).toHaveTextContent("Autopilot: Stopped");
    });
  });
});
