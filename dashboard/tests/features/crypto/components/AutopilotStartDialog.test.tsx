import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { AutopilotStartDialog } from "@/features/crypto/components/AutopilotStartDialog";
import * as fx from "@tests/support/fixtures";
import { mockApi, renderAt } from "@tests/support/mockApi";

const URL = "GET /api/crypto/autopilot/catalogue";

function dialog(props: Partial<Parameters<typeof AutopilotStartDialog>[0]> = {}) {
  return (
    <AutopilotStartDialog
      desk="testnet"
      busy={false}
      error={null}
      onConfirm={vi.fn()}
      onClose={vi.fn()}
      {...props}
    />
  );
}

describe("AutopilotStartDialog", () => {
  it("shows a broken strategy disabled and unticked with its error, the others stay usable", async () => {
    const onConfirm = vi.fn();
    const user = userEvent.setup();
    mockApi({
      [URL]: {
        body: {
          ...fx.cryptoAutopilotCatalogue,
          testnet: [
            fx.cryptoAutopilotCatalogue.testnet[0],
            { spec: "broken.yaml", name: "broken.yaml", timeframe: "", pairs: [], error: "bad yaml on line 3" },
          ],
        },
      },
    });
    renderAt(dialog({ onConfirm }), "/crypto");
    const good = await screen.findByRole("checkbox", { name: /Breakout B/ });
    const bad = screen.getByRole("checkbox", { name: /broken\.yaml/ });
    expect(good).toBeChecked();
    expect(good).toBeEnabled();
    expect(bad).toBeDisabled();
    expect(bad).not.toBeChecked();
    expect(screen.getByText(/bad yaml on line 3/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /Confirm start/i }));
    expect(onConfirm).toHaveBeenCalledWith(["crypto_breakout_4h.yaml"]);
  });

  it("disables confirm when every strategy is broken", async () => {
    mockApi({
      [URL]: {
        body: {
          ...fx.cryptoAutopilotCatalogue,
          testnet: [{ spec: "broken.yaml", name: "broken.yaml", timeframe: "", pairs: [], error: "bad" }],
        },
      },
    });
    renderAt(dialog(), "/crypto");
    await screen.findByRole("checkbox", { name: /broken\.yaml/ });
    expect(screen.getByRole("button", { name: /Confirm start/i })).toBeDisabled();
  });

  it("shows the load failure and keeps confirm disabled", async () => {
    mockApi({ [URL]: { status: 500, body: { detail: "catalogue exploded" } } });
    renderAt(dialog(), "/crypto");
    expect(await screen.findByText(/catalogue exploded/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Confirm start/i })).toBeDisabled();
  });

  it("says so when the desk has no strategies and keeps confirm disabled", async () => {
    mockApi({ [URL]: { body: { ...fx.cryptoAutopilotCatalogue, testnet: [] } } });
    renderAt(dialog(), "/crypto");
    expect(await screen.findByText(/No strategies are available for this desk/)).toBeInTheDocument();
    await waitFor(() => {
      expect(screen.getByRole("button", { name: /Confirm start/i })).toBeDisabled();
    });
  });
});
