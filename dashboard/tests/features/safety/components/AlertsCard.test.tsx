import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { AlertsCard } from "@/features/safety/components/AlertsCard";
import * as fx from "@tests/support/fixtures";
import { mockApi, renderAt } from "@tests/support/mockApi";

describe("AlertsCard", () => {
  it("says alerts are on, lists the triggers and the last sent time", async () => {
    mockApi({ "GET /api/alerts/status": { body: fx.alertsOn } });
    renderAt(<AlertsCard hasSession={true} />, "/safety");
    expect(await screen.findByText(/Telegram alerts: on/)).toBeInTheDocument();
    expect(screen.getByText(/a desk halts/i)).toBeInTheDocument();
    expect(screen.getByText(/strategy is auto-paused/i)).toBeInTheDocument();
    expect(screen.getByText(/data hold starts or lifts/i)).toBeInTheDocument();
    expect(screen.getByText(/crypto kill switch/i)).toBeInTheDocument();
    expect(screen.getByText(/5 Jan 09:30 UTC/)).toBeInTheDocument();
  });

  it("tells the owner what to add to .env when off, and disables the test button", async () => {
    mockApi({ "GET /api/alerts/status": { body: fx.alertsOff } });
    renderAt(<AlertsCard hasSession={true} />, "/safety");
    expect(await screen.findByText(/Telegram alerts: off/)).toHaveTextContent(
      /TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID to the \.env file and restart the server/,
    );
    expect(screen.getByRole("button", { name: /Send test alert/i })).toBeDisabled();
  });

  it("disables the test button without a session", async () => {
    mockApi({ "GET /api/alerts/status": { body: fx.alertsOn } });
    renderAt(<AlertsCard hasSession={false} />, "/safety");
    await screen.findByText(/Telegram alerts: on/);
    expect(screen.getByRole("button", { name: /Send test alert/i })).toBeDisabled();
  });

  it("shows the last error", async () => {
    mockApi({
      "GET /api/alerts/status": { body: { ...fx.alertsOn, last_error: "chat not found" } },
    });
    renderAt(<AlertsCard hasSession={true} />, "/safety");
    expect(await screen.findByText(/chat not found/)).toBeInTheDocument();
  });

  it("sends a test alert and shows the result", async () => {
    const user = userEvent.setup();
    const calls = mockApi({
      "GET /api/alerts/status": { body: fx.alertsOn },
      "POST /api/alerts/test": {
        body: { ...fx.alertsOn, last_sent_at: "2024-01-05T10:00:00Z" },
      },
    });
    renderAt(<AlertsCard hasSession={true} />, "/safety");
    await user.click(await screen.findByRole("button", { name: /Send test alert/i }));
    await waitFor(() => {
      expect(calls.some((c) => c.method === "POST" && c.url.pathname === "/api/alerts/test")).toBe(
        true,
      );
    });
    expect(await screen.findByText(/Test alert sent/i)).toBeInTheDocument();
    expect(screen.getByText(/5 Jan 10:00 UTC/)).toBeInTheDocument();
  });

  it("shows the failure when the test alert did not go through", async () => {
    const user = userEvent.setup();
    mockApi({
      "GET /api/alerts/status": { body: fx.alertsOn },
      "POST /api/alerts/test": { body: { ...fx.alertsOn, last_error: "timed out" } },
    });
    renderAt(<AlertsCard hasSession={true} />, "/safety");
    await user.click(await screen.findByRole("button", { name: /Send test alert/i }));
    expect(await screen.findByText(/Test alert failed/i)).toHaveTextContent(/timed out/);
  });
});
