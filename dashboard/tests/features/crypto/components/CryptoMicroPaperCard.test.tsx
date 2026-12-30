import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { CryptoMicroPaperCard } from "@/features/crypto/components/CryptoMicroPaperCard";
import * as fx from "@tests/support/fixtures";
import { mockApi, renderAt } from "@tests/support/mockApi";

function paperRoutes(overrides: Record<string, unknown> = {}) {
  return {
    "GET /api/crypto/paper": { body: fx.cryptoPaper },
    "GET /api/crypto/spot-rules": { body: fx.cryptoSpotRules },
    "GET /api/crypto/deposits": { body: fx.cryptoDeposits },
    "POST /api/crypto/paper/reset": {
      body: {
        ...fx.cryptoPaper,
        start_equity_usdt: "25.00",
        cash_usdt: "25.00",
        equity_usdt: "25.00",
        realised_pnl_usdt: "0.00",
        unrealised_pnl_usdt: "0.00",
        total_fees_usdt: "0.00",
        positions: [],
        closed_trades: [],
        trade_count: 0,
        win_rate_pct: null,
        avg_r: null,
      },
    },
    "POST /api/crypto/deposits": {
      body: {
        entry: {
          time: "2024-01-06T00:00:00Z",
          kind: "deposit",
          amount_usdt: "10.00",
          ngn_amount: "16500",
          effective_ngn_rate: "1650.00",
          equity_before_usdt: "20.00",
          note: "Top-up P2P",
        },
        summary: {
          ...fx.cryptoDeposits.summary,
          net_deposits_usdt: "30.00",
          total_deposited_usdt: "30.00",
          avg_ngn_rate: "1616.67",
        },
      },
    },
    ...overrides,
  };
}

describe("CryptoMicroPaperCard", () => {
  it("renders Paper Desk tab with MICRO MODE, equity/cash, active limits, open/closed trades, and resets paper desk", async () => {
    const user = userEvent.setup();
    const calls = mockApi(paperRoutes());

    renderAt(<CryptoMicroPaperCard hasSession={true} />, "/crypto");

    const card = await screen.findByTestId("crypto-micro-paper-card");
    expect(await within(card).findByText("MICRO MODE")).toBeInTheDocument();
    expect(within(card).getByText("20.00 USDT")).toBeInTheDocument();
    expect(within(card).getByText("12.00 USDT")).toBeInTheDocument();
    expect(within(card).getByText(/1\.5%/)).toBeInTheDocument();
    expect(within(card).getByText(/6%/)).toBeInTheDocument();
    expect(within(card).getByText(/12%/)).toBeInTheDocument();
    expect(within(card).getByText(/30%/)).toBeInTheDocument();

    // Open position + EXPLORE badge
    expect(within(card).getByText("SOLUSDT_SPOT")).toBeInTheDocument();
    expect(within(card).getByText("EXPLORE")).toBeInTheDocument();

    // Closed trade
    expect(within(card).getByText("BTCUSDT_SPOT")).toBeInTheDocument();
    expect(within(card).getByText("take_profit")).toBeInTheDocument();

    const paperCallsBefore = calls.filter(
      (c) => c.method === "GET" && c.url.pathname === "/api/crypto/paper",
    ).length;
    const depositCallsBefore = calls.filter(
      (c) => c.method === "GET" && c.url.pathname === "/api/crypto/deposits",
    ).length;

    const floatInput = within(card).getByRole("textbox", {
      name: /Paper starting float \(USDT\)/i,
    });
    await user.clear(floatInput);
    await user.type(floatInput, "25");

    await user.click(
      within(card).getByRole("button", { name: /Reset paper desk/i }),
    );

    await waitFor(() => {
      const resetCall = calls.find(
        (c) =>
          c.method === "POST" && c.url.pathname === "/api/crypto/paper/reset",
      );
      expect(resetCall).toBeDefined();
      expect(resetCall?.body).toEqual({ start_equity_usdt: 25 });
    });

    await waitFor(() => {
      expect(
        calls.filter(
          (c) => c.method === "GET" && c.url.pathname === "/api/crypto/paper",
        ).length,
      ).toBeGreaterThan(paperCallsBefore);
      expect(
        calls.filter(
          (c) => c.method === "GET" && c.url.pathname === "/api/crypto/deposits",
        ).length,
      ).toBeGreaterThan(depositCallsBefore);
    });
  });

  it("renders RISK HALVED badge when anti_martingale_halved is true and disables reset without session", async () => {
    mockApi(
      paperRoutes({
        "GET /api/crypto/paper": {
          body: {
            ...fx.cryptoPaper,
            positions: [],
            closed_trades: [],
            trade_count: 0,
            win_rate_pct: null,
            avg_r: null,
            effective_limits: {
              is_micro_active: true,
              anti_martingale_halved: true,
              risk_pct: "0.75",
              max_risk_pct: "3",
              daily_loss_pct: "6",
              weekly_loss_pct: "12",
              max_drawdown_pct: "30",
              max_group_risk_pct: "4",
            },
          },
        },
      }),
    );

    renderAt(<CryptoMicroPaperCard hasSession={false} />, "/crypto");

    const card = await screen.findByTestId("crypto-micro-paper-card");
    expect(
      await within(card).findByText(/RISK HALVED \(DD ≥ 10%\)/i),
    ).toBeInTheDocument();
    expect(
      within(card).getByRole("button", { name: /Reset paper desk/i }),
    ).toBeDisabled();
  });

  it("renders Spot Rules & Fees tab with fees, round-trip, 8x target, min quote, and offline warning alert", async () => {
    const user = userEvent.setup();
    mockApi(
      paperRoutes({
        "GET /api/crypto/spot-rules": {
          body: {
            ...fx.cryptoSpotRules,
            source: "fallback",
            warning:
              "Gate.io spot rules unavailable; using conservative defaults.",
          },
        },
      }),
    );

    renderAt(<CryptoMicroPaperCard hasSession={true} />, "/crypto");

    const card = await screen.findByTestId("crypto-micro-paper-card");
    await user.click(
      within(card).getByRole("tab", { name: /Spot Rules & Fees/i }),
    );
    const rulesPanel = within(card).getByRole("tabpanel", {
      name: /Spot Rules & Fees/i,
    });

    expect(
      await within(rulesPanel).findByText(
        /Gate\.io spot rules unavailable; using conservative defaults\./i,
      ),
    ).toBeInTheDocument();

    for (const sym of ["BTCUSDT_SPOT", "ETHUSDT_SPOT", "SOLUSDT_SPOT"]) {
      expect(within(rulesPanel).getByText(sym)).toBeInTheDocument();
    }
    expect(within(rulesPanel).getAllByText("0.20%").length).toBe(3);
    expect(within(rulesPanel).getAllByText("0.40%").length).toBe(3);
    expect(within(rulesPanel).getAllByText("3.20%").length).toBe(3);
    expect(within(rulesPanel).getAllByText("$3").length).toBe(3);
    expect(within(rulesPanel).getAllByText("Tradable").length).toBe(3);
  });

  it("renders Deposits vs Returns (TWR) tab and submits a cashflow entry to POST /api/crypto/deposits", async () => {
    const user = userEvent.setup();
    const calls = mockApi(paperRoutes());

    renderAt(<CryptoMicroPaperCard hasSession={true} />, "/crypto");

    const card = await screen.findByTestId("crypto-micro-paper-card");
    await user.click(
      within(card).getByRole("tab", { name: /Deposits vs Returns \(TWR\)/i }),
    );
    const depositsPanel = within(card).getByRole("tabpanel", {
      name: /Deposits vs Returns \(TWR\)/i,
    });

    expect(await within(depositsPanel).findByText(/5\.00%/)).toBeInTheDocument();
    expect(within(depositsPanel).getByText(/1\.00 USDT/)).toBeInTheDocument();
    expect(within(depositsPanel).getByText(/20\.00 USDT/)).toBeInTheDocument();
    expect(
      within(depositsPanel).getAllByText(/1600\.00 NGN\/USDT/).length,
    ).toBeGreaterThanOrEqual(1);
    expect(within(depositsPanel).getByText("Initial P2P float")).toBeInTheDocument();

    const depositCallsBefore = calls.filter(
      (c) => c.method === "GET" && c.url.pathname === "/api/crypto/deposits",
    ).length;
    const paperCallsBefore = calls.filter(
      (c) => c.method === "GET" && c.url.pathname === "/api/crypto/paper",
    ).length;

    const amountInput = within(depositsPanel).getByRole("textbox", {
      name: /Amount \(USDT\)/i,
    });
    const ngnInput = within(depositsPanel).getByRole("textbox", {
      name: /NGN amount/i,
    });
    const noteInput = within(depositsPanel).getByRole("textbox", { name: /Note/i });

    await user.type(amountInput, "10");
    await user.type(ngnInput, "16500");
    await user.type(noteInput, "Top-up P2P");

    // Live effective rate preview
    expect(
      within(depositsPanel).getByText(/1650\.00 NGN\/USDT/),
    ).toBeInTheDocument();

    await user.click(
      within(depositsPanel).getByRole("button", { name: /Log cashflow/i }),
    );

    await waitFor(() => {
      const postCall = calls.find(
        (c) => c.method === "POST" && c.url.pathname === "/api/crypto/deposits",
      );
      expect(postCall).toBeDefined();
      expect(postCall?.body).toEqual({
        kind: "deposit",
        amount_usdt: 10,
        ngn_amount: 16500,
        note: "Top-up P2P",
      });
    });

    await waitFor(() => {
      expect(
        calls.filter(
          (c) => c.method === "GET" && c.url.pathname === "/api/crypto/deposits",
        ).length,
      ).toBeGreaterThan(depositCallsBefore);
      expect(
        calls.filter(
          (c) => c.method === "GET" && c.url.pathname === "/api/crypto/paper",
        ).length,
      ).toBeGreaterThan(paperCallsBefore);
    });
  });
});
