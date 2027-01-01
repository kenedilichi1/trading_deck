import { MantineProvider } from "@mantine/core";
import { MemoryRouter } from "react-router-dom";
import { deskTheme } from "@/theme/theme";
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { ShadowCard } from "@/features/crypto/components/ShadowCard";
import * as fx from "@tests/support/fixtures";
import { mockApi, renderAt } from "@tests/support/mockApi";

const routes = (overrides: Record<string, unknown> = {}) => ({
  "GET /api/crypto/shadow/summary": { body: fx.shadowSummary },
  "GET /api/crypto/shadow": { body: fx.shadowSignals },
  ...overrides,
});

describe("ShadowCard", () => {
  it("shows the plain-words text, counts and outcome-coloured average R per reason", async () => {
    mockApi(routes());
    renderAt(<ShadowCard />, "/crypto");
    const card = await screen.findByTestId("shadow-card");
    expect(within(card).getByText("Blocked trades (shadow)")).toBeInTheDocument();
    const saved = await within(card).findByTestId("shadow-reason-fee_gate");
    expect(
      within(saved).getByText(
        "The fee gate blocked 2 signals; 2 resolved, averaging -1.50R net, so blocking them saved you money.",
      ),
    ).toBeInTheDocument();
    expect(within(saved).getByText("-1.50R")).toHaveAttribute("data-color", "teal");
    expect(within(saved).getByText("0 winners / 2 losers")).toBeInTheDocument();
    const cost = within(card).getByTestId("shadow-reason-cooldown");
    expect(within(cost).getByText("+0.80R")).toHaveAttribute("data-color", "red");
    expect(within(cost).getByText("2 winners / 1 losers")).toBeInTheDocument();
    expect(
      within(card).getByText(
        "Negative R here means the blocked trade would have lost — the rule saved you money.",
      ),
    ).toBeInTheDocument();
  });

  it.each(["kill_switch", "loss_limit"])(
    "shows the %s row as a safety stop: no R, no verdict colour, no winners or losers",
    async (reason) => {
      mockApi(routes());
      renderAt(<ShadowCard />, "/crypto");
      const row = await screen.findByTestId(`shadow-reason-${reason}`);
      expect(row).toHaveTextContent("not judged");
      expect(within(row).getByText("Safety stop")).toBeInTheDocument();
      expect(row.querySelector("[data-color]")).toBeNull();
      expect(row).not.toHaveTextContent("null");
    },
  );

  it("counts safety-stop signals per strategy, apart from the judged ones", async () => {
    mockApi(routes());
    renderAt(<ShadowCard />, "/crypto");
    const card = await screen.findByTestId("shadow-card");
    expect(within(card).getByRole("columnheader", { name: "Safety stops" })).toBeInTheDocument();
    const row = await within(card).findByTestId("shadow-strategy-testnet-crypto_trend_4h");
    expect(within(row).getAllByRole("cell")[4]).toHaveTextContent("2");
  });

  it("lists strategies with signals, resolved, pending, expectancy and win rate", async () => {
    mockApi(routes());
    renderAt(<ShadowCard />, "/crypto");
    const row = await screen.findByTestId("shadow-strategy-testnet-crypto_trend_4h");
    expect(within(row).getByText("5")).toBeInTheDocument();
    expect(within(row).getByText("4")).toBeInTheDocument();
    expect(within(row).getByText("-0.25R")).toBeInTheDocument();
    expect(within(row).getByText("50%")).toBeInTheDocument();
    const empty = screen.getByTestId("shadow-strategy-testnet-crypto_meanrev_4h");
    expect(within(empty).getAllByText("—").length).toBe(2);
  });

  it("shows a calm empty state, not an error", async () => {
    mockApi(routes({ "GET /api/crypto/shadow/summary": { body: { reasons: [], strategies: [], warnings: [] } } }));
    renderAt(<ShadowCard />, "/crypto");
    expect(
      await screen.findByText(
        "No blocked signals yet. Signals the rules stop will appear here and be scored as the market moves.",
      ),
    ).toBeInTheDocument();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("shows warnings in an alert", async () => {
    mockApi(routes({ "GET /api/crypto/shadow/summary": { body: { ...fx.shadowSummary, warnings: ["1 signal has no bars"] } } }));
    renderAt(<ShadowCard />, "/crypto");
    expect(await screen.findByText("1 signal has no bars")).toBeInTheDocument();
  });

  it("switches desks and asks the API for that desk", async () => {
    const user = userEvent.setup();
    const calls = mockApi(routes());
    renderAt(<ShadowCard />, "/crypto");
    await screen.findByTestId("shadow-reason-fee_gate");
    expect(calls.find((c) => c.url.pathname === "/api/crypto/shadow/summary")?.url.searchParams.get("desk")).toBeNull();
    await user.click(screen.getByRole("radio", { name: "Spot Paper" }));
    await waitFor(() => {
      expect(
        calls.some(
          (c) => c.url.pathname === "/api/crypto/shadow/summary" && c.url.searchParams.get("desk") === "spot_paper",
        ),
      ).toBe(true);
    });
  });

  it("opens a reason's individual signals, showing pending as 'waiting for bars'", async () => {
    const user = userEvent.setup();
    const calls = mockApi(routes());
    renderAt(<ShadowCard />, "/crypto");
    await user.click(await screen.findByTestId("shadow-reason-fee_gate"));
    const modal = await screen.findByRole("dialog");
    const done = await within(modal).findByTestId("shadow-signal-sh-1");
    expect(within(done).getByText("BTCUSDT")).toBeInTheDocument();
    expect(within(done).getByText("64000.00 / 62500.00 / 67000.00")).toBeInTheDocument();
    expect(within(done).getByText("stop")).toBeInTheDocument();
    expect(within(done).getByText("-1.50R")).toBeInTheDocument();
    const pending = within(modal).getByTestId("shadow-signal-sh-2");
    expect(within(pending).getByText("waiting for bars")).toBeInTheDocument();
    const call = calls.find((c) => c.url.pathname === "/api/crypto/shadow");
    expect(call?.url.searchParams.get("reason")).toBe("fee_gate");
  });

  it("shows the colour legend and colours each signal's net R in the modal", async () => {
    const user = userEvent.setup();
    mockApi(
      routes({
        "GET /api/crypto/shadow": {
          body: {
            ...fx.shadowSignals,
            signals: [
              fx.shadowSignal({ signal_id: "s-saved", net_r: -1.5 }),
              fx.shadowSignal({ signal_id: "s-cost", net_r: 2.0 }),
              fx.shadowSignal({ signal_id: "s-kill", reason: "kill_switch", net_r: -1.0 }),
            ],
          },
        },
      }),
    );
    renderAt(<ShadowCard />, "/crypto");
    await user.click(await screen.findByTestId("shadow-reason-fee_gate"));
    const modal = await screen.findByRole("dialog");
    await within(modal).findByTestId("shadow-signal-s-saved");
    expect(
      within(modal).getByText(
        "Negative R here means the blocked trade would have lost — the rule saved you money.",
      ),
    ).toBeInTheDocument();
    const saved = within(within(modal).getByTestId("shadow-signal-s-saved")).getByText("-1.50R");
    expect(saved).toHaveAttribute("data-color", "teal");
    const cost = within(within(modal).getByTestId("shadow-signal-s-cost")).getByText("2.00R");
    expect(cost).toHaveAttribute("data-color", "red");
    const kill = within(within(modal).getByTestId("shadow-signal-s-kill")).getByText("-1.00R");
    expect(kill).not.toHaveAttribute("data-color");
  });

  it("opens a strategy's signals filtered by strategy and desk", async () => {
    const user = userEvent.setup();
    const calls = mockApi(routes());
    renderAt(<ShadowCard />, "/crypto");
    await user.click(await screen.findByTestId("shadow-strategy-testnet-crypto_trend_4h"));
    await screen.findByTestId("shadow-signal-sh-1");
    const call = calls.find((c) => c.url.pathname === "/api/crypto/shadow");
    expect(call?.url.searchParams.get("strategy")).toBe("crypto_trend_4h");
    expect(call?.url.searchParams.get("desk")).toBe("testnet");
  });

  it("reloads when the cycle refresh key changes", async () => {
    const calls = mockApi(routes());
    const { rerender } = renderAt(<ShadowCard refreshKey={0} />, "/crypto");
    await screen.findByTestId("shadow-reason-fee_gate");
    const before = calls.filter((c) => c.url.pathname === "/api/crypto/shadow/summary").length;
    rerender(
      <MantineProvider theme={deskTheme}>
        <MemoryRouter initialEntries={["/crypto"]}>
          <ShadowCard refreshKey={1} />
        </MemoryRouter>
      </MantineProvider>,
    );
    await waitFor(() => {
      expect(calls.filter((c) => c.url.pathname === "/api/crypto/shadow/summary").length).toBeGreaterThan(before);
    });
  });
});
