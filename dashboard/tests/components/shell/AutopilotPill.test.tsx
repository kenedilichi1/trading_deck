import { screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { AutopilotPill } from "@/components/shell/AutopilotPill";
import * as fx from "@tests/support/fixtures";
import { mockApi, renderAt } from "@tests/support/mockApi";

describe("AutopilotPill", () => {
  it("shows the autopilot state", async () => {
    mockApi({ "GET /api/crypto/autopilot": { body: fx.cryptoAutopilotRunning } });
    renderAt(<AutopilotPill />, "/crypto");
    expect(await screen.findByTestId("autopilot-pill")).toHaveTextContent("Autopilot: Running");
  });
});
