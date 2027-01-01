import { MantineProvider } from "@mantine/core";
import { screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { deskTheme } from "@/theme/theme";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { ScorecardCard } from "@/features/crypto/components/ScorecardCard";
import * as fx from "@tests/support/fixtures";
import { mockApi, renderAt } from "@tests/support/mockApi";

const routes = (overrides: Record<string, unknown> = {}) => ({
  "GET /api/crypto/scorecard": { body: fx.cryptoScorecard },
  "GET /api/crypto/ledger": { body: fx.cryptoLedger },
  ...overrides,
});

describe("ScorecardCard", () => {
  it("explains it is judged in R and on $20, and lists one row per strategy", async () => {
    mockApi(routes());
    renderAt(<ScorecardCard />, "/crypto");
    const card = await screen.findByTestId("scorecard-card");
    expect(
      await within(card).findByText(
        "Judged in R and as if traded on $20. Testnet dollar profit is not the goal.",
      ),
    ).toBeInTheDocument();
    const row = await within(card).findByTestId("scorecard-row-testnet-crypto_trend_4h");
    expect(within(row).getByText("12")).toBeInTheDocument();
    expect(within(row).getByText("+0.32R")).toBeInTheDocument();
    expect(within(row).getByText("50%")).toBeInTheDocument();
    expect(within(row).getByText("+1.80R")).toBeInTheDocument();
    expect(within(row).getByText("-1.00R")).toBeInTheDocument();
    expect(within(row).getByText("3.50R")).toBeInTheDocument();
    expect(within(row).getByText("75%")).toBeInTheDocument();
    expect(within(row).getByText("+0.21R")).toBeInTheDocument();
    expect(within(row).getByText("83% (needs ~28 more trades)")).toBeInTheDocument();
    expect(within(card).getByText(/Placeable & passes gate at \$20/)).toBeInTheDocument();
  });

  it("flags a paused strategy with a red Paused badge and its reason, also in All view", async () => {
    mockApi(
      routes({
        "GET /api/crypto/scorecard": {
          body: {
            ...fx.cryptoScorecard,
            rows: [
              fx.scorecardRow(),
              fx.scorecardRow({
                desk: "spot_paper",
                strategy: "crypto_meanrev_4h",
                paused: true,
                pause_reason: "fell 10.4R below its peak (limit 10R)",
                paused_at: "2024-02-01T10:00:00Z",
              }),
            ],
          },
        },
      }),
    );
    renderAt(<ScorecardCard />, "/crypto");
    const paused = await screen.findByTestId("scorecard-row-spot_paper-crypto_meanrev_4h");
    const badge = within(paused).getByTestId("scorecard-paused");
    expect(badge).toHaveTextContent("Paused");
    expect(badge.getAttribute("style")).toContain("red");
    expect(within(paused).getByText("fell 10.4R below its peak (limit 10R)")).toBeInTheDocument();
    const active = screen.getByTestId("scorecard-row-testnet-crypto_trend_4h");
    expect(within(active).queryByText("Paused")).toBeNull();
  });

  it("reads as two labelled groups: the research book and what counts for going live", async () => {
    mockApi(routes());
    renderAt(<ScorecardCard />, "/crypto");
    const card = await screen.findByTestId("scorecard-card");
    await within(card).findByTestId("scorecard-row-testnet-crypto_trend_4h");
    expect(within(card).getByText("Research book (all trades)")).toBeInTheDocument();
    expect(
      within(card).getByText("Counts for going live (at $20, 8\u00d7 fee gate)"),
    ).toBeInTheDocument();
    const row = within(card).getByTestId("scorecard-row-testnet-crypto_trend_4h");
    // Promotion group uses the reality trade count (9), not the research count (12).
    expect(within(row).getByText("9")).toBeInTheDocument();
    expect(within(row).getByText("12")).toBeInTheDocument();
    // Confidence is the promotion psr (83%), not the research psr (90%).
    expect(within(row).getByText("83% (needs ~28 more trades)")).toBeInTheDocument();
    expect(within(row).queryByText(/90%/)).toBeNull();
  });

  it("explains trades that only passed the research gate or would be refused at $20", async () => {
    mockApi(
      routes({
        "GET /api/crypto/scorecard": {
          body: {
            ...fx.cryptoScorecard,
            rows: [fx.scorecardRow({ research_gate_trades: 5, refused_at_capital_other: 2 })],
          },
        },
      }),
    );
    renderAt(<ScorecardCard />, "/crypto");
    const row = await screen.findByTestId("scorecard-row-testnet-crypto_trend_4h");
    expect(row).toHaveTextContent(
      "5 trades only passed the research gate. 2 other trades would be refused at $20 (not placeable, or failing the 8\u00d7 fee gate). None of these count toward going live.",
    );
  });

  it("shows only the part of the research note that has a count", async () => {
    mockApi(
      routes({
        "GET /api/crypto/scorecard": {
          body: {
            ...fx.cryptoScorecard,
            rows: [fx.scorecardRow({ research_gate_trades: 0, refused_at_capital_other: 3 })],
          },
        },
      }),
    );
    renderAt(<ScorecardCard />, "/crypto");
    const row = await screen.findByTestId("scorecard-row-testnet-crypto_trend_4h");
    expect(row).toHaveTextContent(
      "3 other trades would be refused at $20 (not placeable, or failing the 8\u00d7 fee gate). None of these count toward going live.",
    );
    expect(row).not.toHaveTextContent(/only passed the research gate/);
  });

  it("shows no research-gate note when no trade depends on it", async () => {
    mockApi(routes());
    renderAt(<ScorecardCard />, "/crypto");
    const row = await screen.findByTestId("scorecard-row-testnet-crypto_trend_4h");
    expect(row).not.toHaveTextContent(/research gate/);
  });

  it("marks research-gate trades in the detail with a badge", async () => {
    const user = userEvent.setup();
    const ledger = {
      ...fx.cryptoLedger,
      trades: fx.cryptoLedger.trades.map((t, i) =>
        i === 0 ? { ...t, research_gate_multiple: "3" } : t,
      ),
    };
    mockApi(routes({ "GET /api/crypto/ledger": { body: ledger } }));
    renderAt(<ScorecardCard />, "/crypto");
    await user.click(await screen.findByTestId("scorecard-row-testnet-crypto_trend_4h"));
    const detail = await screen.findByRole("dialog");
    const marked = await within(detail).findByTestId("ledger-row-t1");
    expect(within(marked).getByText("research 3\u00d7")).toBeInTheDocument();
    expect(within(within(detail).getByTestId("ledger-row-t2")).queryByText(/research/)).toBeNull();
  });

  it("shows dashes for nulls, 'not enough trades yet', and red for negative expectancy", async () => {
    mockApi(routes());
    renderAt(<ScorecardCard />, "/crypto");
    const row = await screen.findByTestId("scorecard-row-spot_paper-crypto_meanrev_4h");
    expect(within(row).getByText("not enough trades yet")).toBeInTheDocument();
    expect(within(row).getAllByText("—").length).toBeGreaterThanOrEqual(3);
    expect(within(row).getByText("-0.40R")).toHaveAttribute("data-color", "red");
    expect(within(row).getByText("3")).toBeInTheDocument();
  });

  it("uses the capital from the API in the labels", async () => {
    mockApi(routes({ "GET /api/crypto/scorecard": { body: { ...fx.cryptoScorecard, capital_usdt: 50 } } }));
    renderAt(<ScorecardCard />, "/crypto");
    expect(await screen.findByText(/Placeable & passes gate at \$50/)).toBeInTheDocument();
    expect(screen.getByText(/as if traded on \$50/)).toBeInTheDocument();
  });

  it("switches desks and asks the API for that desk", async () => {
    const user = userEvent.setup();
    const calls = mockApi(routes());
    renderAt(<ScorecardCard />, "/crypto");
    await screen.findByTestId("scorecard-row-testnet-crypto_trend_4h");
    expect(calls.find((c) => c.url.pathname === "/api/crypto/scorecard")?.url.searchParams.get("desk")).toBeNull();
    await user.click(screen.getByRole("radio", { name: "Spot Paper" }));
    await waitFor(() => { expect(
        calls.some(
          (c) => c.url.pathname === "/api/crypto/scorecard" && c.url.searchParams.get("desk") === "spot_paper",
        ),
      ).toBe(true); },
    );
    await user.click(screen.getByRole("radio", { name: "Testnet" }));
    await waitFor(() => { expect(calls.some((c) => c.url.searchParams.get("desk") === "testnet")).toBe(true); },
    );
  });

  it("shows API warnings in an alert", async () => {
    mockApi(routes({ "GET /api/crypto/scorecard": { body: { ...fx.cryptoScorecard, warnings: ["2 trades have no price"] } } }));
    renderAt(<ScorecardCard />, "/crypto");
    expect(await screen.findByText("2 trades have no price")).toBeInTheDocument();
  });

  it("reads as normal, not an error, when there are no trades", async () => {
    mockApi(routes({ "GET /api/crypto/scorecard": { body: { capital_usdt: 20, rows: [], warnings: [] } } }));
    renderAt(<ScorecardCard />, "/crypto");
    expect(
      await screen.findByText("No closed trades yet. Trades appear here as the autopilot takes them."),
    ).toBeInTheDocument();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("reloads when the cycle refresh key changes", async () => {
    const calls = mockApi(routes());
    const { rerender } = renderAt(<ScorecardCard refreshKey={0} />, "/crypto");
    await screen.findByTestId("scorecard-row-testnet-crypto_trend_4h");
    const before = calls.filter((c) => c.url.pathname === "/api/crypto/scorecard").length;
    rerender(
      <MantineProvider theme={deskTheme}>
        <MemoryRouter>
          <ScorecardCard refreshKey={1} />
        </MemoryRouter>
      </MantineProvider>,
    );
    await waitFor(() => { expect(calls.filter((c) => c.url.pathname === "/api/crypto/scorecard").length).toBeGreaterThan(before); },
    );
  });

  it("polls slowly on its own", async () => {
    const calls = mockApi(routes());
    renderAt(<ScorecardCard pollMs={30} />, "/crypto");
    await waitFor(() => { expect(calls.filter((c) => c.url.pathname === "/api/crypto/scorecard").length).toBeGreaterThanOrEqual(2); },
    );
  });

  it("opens a detail view with the $20 curve and that strategy's trades", async () => {
    const user = userEvent.setup();
    const calls = mockApi(routes());
    renderAt(<ScorecardCard />, "/crypto");
    await user.click(await screen.findByTestId("scorecard-row-testnet-crypto_trend_4h"));
    const detail = await screen.findByRole("dialog");
    expect(within(detail).getByText(/\$20 equity curve/)).toBeInTheDocument();
    expect(await within(detail).findByText("BTCUSDT")).toBeInTheDocument();
    const ledgerCall = calls.find((c) => c.url.pathname === "/api/crypto/ledger");
    expect(ledgerCall?.url.searchParams.get("strategy")).toBe("crypto_trend_4h");
    expect(ledgerCall?.url.searchParams.get("desk")).toBe("testnet");
    const good = within(detail).getByTestId("ledger-row-t1");
    expect(within(good).getByText("+2.00R")).toBeInTheDocument();
    expect(within(good).getByText("+1.90R")).toBeInTheDocument();
    expect(within(good).getByText("Yes")).toBeInTheDocument();
    const bad = within(detail).getByTestId("ledger-row-t2");
    expect(within(bad).getByText(/No/)).toBeInTheDocument();
    expect(within(bad).getByText(/below min contract/)).toBeInTheDocument();
    expect(within(detail).queryByText(/stopped at the drawdown limit/i)).toBeNull();
  });

  it("says when the $20 curve stopped at the drawdown limit", async () => {
    const user = userEvent.setup();
    mockApi(routes({ "GET /api/crypto/ledger": { body: { ...fx.cryptoLedger, trades: [], count: 0 } } }));
    renderAt(<ScorecardCard />, "/crypto");
    await user.click(await screen.findByTestId("scorecard-row-spot_paper-crypto_meanrev_4h"));
    const detail = await screen.findByRole("dialog");
    expect(within(detail).getByText(/stopped at the drawdown limit/i)).toBeInTheDocument();
    expect(await within(detail).findByText("No closed trades yet. Trades appear here as the autopilot takes them.")).toBeInTheDocument();
  });

  it("says plainly when trades are missing or only estimated", async () => {
    mockApi(
      routes({
        "GET /api/crypto/scorecard": {
          body: {
            ...fx.cryptoScorecard,
            unresolved: 2,
            unpriced_trades: 1,
            rows: [fx.scorecardRow({ estimated_trades: 3 })],
          },
        },
      }),
    );
    renderAt(<ScorecardCard />, "/crypto");
    const card = await screen.findByTestId("scorecard-card");
    const note = await within(card).findByTestId("scorecard-gaps");
    expect(note).toHaveTextContent("1 trade has no price and is left out of the numbers.");
    expect(note).toHaveTextContent("2 trades could not be rebuilt.");
    expect(note).toHaveTextContent("3 trades are estimated from the journal (no exchange record).");
  });

  it("shows no gaps note when every trade is priced from the exchange", async () => {
    mockApi(routes());
    renderAt(<ScorecardCard />, "/crypto");
    await screen.findByTestId("scorecard-row-testnet-crypto_trend_4h");
    expect(screen.queryByTestId("scorecard-gaps")).not.toBeInTheDocument();
  });

  it("breaks the $20 curve skips down by reason and says what the curve models", async () => {
    const user = userEvent.setup();
    mockApi(routes());
    renderAt(<ScorecardCard />, "/crypto");
    await user.click(await screen.findByTestId("scorecard-row-testnet-crypto_trend_4h"));
    const dialog = await screen.findByRole("dialog");
    expect(dialog).toHaveTextContent(
      "Took 9 trades. Skipped 3: 2 not placeable at $20, 1 refused by the fee gate.",
    );
    expect(dialog).toHaveTextContent(
      "Curve model: fixed $20 size; micro drawdown, daily and weekly loss stops; no concurrency or group-risk limits",
    );
  });

  it("labels the going-live gate with the multiple from the config, not a fixed 8x", async () => {
    mockApi(
      routes({
        "GET /api/crypto/scorecard": {
          body: {
            ...fx.cryptoScorecard,
            promotion_fee_multiple: 6,
            rows: [fx.scorecardRow({ research_gate_trades: 1, refused_at_capital_other: 2 })],
          },
        },
      }),
    );
    renderAt(<ScorecardCard />, "/crypto");
    const card = await screen.findByTestId("scorecard-card");
    expect(
      await within(card).findByText("Counts for going live (at $20, 6\u00d7 fee gate)"),
    ).toBeInTheDocument();
    expect(card).toHaveTextContent("2 other trades would be refused at $20 (not placeable, or failing the 6\u00d7 fee gate)");
  });
});
