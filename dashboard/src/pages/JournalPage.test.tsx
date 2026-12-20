import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { App } from "../App";
import { drawn, resetDrawn } from "../test/chartStub";
import * as fx from "../test/fixtures";
import { mockApi, renderAt } from "../test/mockApi";

beforeEach(resetDrawn);

const routes = {
  "GET /api/runs": { body: [fx.run] },
  "GET /api/overview": { body: fx.overview },
  "GET /api/trades": { body: fx.trades },
  "GET /api/decisions/d1": { body: fx.decisionDetail },
  "GET /api/bars": { body: fx.bars(6) },
};
const path = `/journal?run=${encodeURIComponent(fx.RUN_ID)}`;

describe("Journal page", () => {
  it("lists closed trades with P&L and exit reason", async () => {
    mockApi(routes);
    renderAt(<App />, path);
    const table = await screen.findByRole("table", { name: /closed trades/i });
    const row = within(table).getAllByRole("row")[1];
    expect(row).toHaveTextContent("EURUSD");
    expect(row).toHaveTextContent("+48.80 USD");
    expect(row).toHaveTextContent("take profit");
  });

  it("draws no chart until a trade is selected", async () => {
    mockApi(routes);
    renderAt(<App />, path);
    await screen.findByRole("table", { name: /closed trades/i });
    expect(drawn.charts).toBe(0);
    expect(screen.getByText(/select a trade/i)).toBeInTheDocument();
  });

  it("charts a selected trade with entry and exit markers and the stop line", async () => {
    const calls = mockApi(routes);
    renderAt(<App />, path);
    await userEvent.click(await screen.findByRole("button", { name: /chart/i }));
    await waitFor(() => {
      expect(drawn.series.find((s) => s.kind === "candlestick")?.data).toHaveLength(6);
    });
    const candles = drawn.series.find((s) => s.kind === "candlestick");
    const texts = candles?.markers.map((m) => (m as { text: string }).text);
    expect(texts).toEqual(expect.arrayContaining([expect.stringMatching(/entry/i), expect.stringMatching(/exit/i)]));
    expect(candles?.markers).toHaveLength(2);
    expect(candles?.priceLines.map((l) => l.title)).toContain("stop");
    const bars = calls.find((c) => c.url.pathname === "/api/bars");
    expect(bars?.url.searchParams.get("timeframe")).toBe("H1"); // learned from the decision
    expect(bars?.url.searchParams.get("symbol")).toBe("EURUSD");
    expect(Date.parse(bars?.url.searchParams.get("start") ?? "")).toBeLessThan(Date.parse(fx.trade.entry_time));
    expect(Date.parse(bars?.url.searchParams.get("end") ?? "")).toBeGreaterThan(Date.parse(fx.trade.exit_time));
  });

  it("opens the selected trade named in the URL", async () => {
    mockApi(routes);
    renderAt(<App />, `${path}&trade=pos-1`);
    await waitFor(() => {
      expect(drawn.series.some((s) => s.kind === "candlestick")).toBe(true);
    });
  });

  it("omits the stop line when the trade has no stop", async () => {
    mockApi({ ...routes, "GET /api/trades": { body: { trades: [{ ...fx.trade, stop_price: null }] } } });
    renderAt(<App />, `${path}&trade=pos-1`);
    await waitFor(() => {
      expect(drawn.series.some((s) => s.kind === "candlestick")).toBe(true);
    });
    expect(drawn.series.find((s) => s.kind === "candlestick")?.priceLines).toHaveLength(0);
  });

  it("shows an empty state with no trades", async () => {
    mockApi({ ...routes, "GET /api/trades": { body: fx.noTrades } });
    renderAt(<App />, path);
    expect(await screen.findByText(/no closed trades/i)).toBeInTheDocument();
  });

  it("shows an error state", async () => {
    mockApi({ ...routes, "GET /api/trades": { status: 500, body: { detail: "fills unreadable" } } });
    renderAt(<App />, path);
    expect(await screen.findByText(/fills unreadable/)).toBeInTheDocument();
  });

  it("explains when the bars for a trade are missing", async () => {
    mockApi({ ...routes, "GET /api/bars": { body: { symbol: "EURUSD", timeframe: "H1", bars: [] } } });
    renderAt(<App />, `${path}&trade=pos-1`);
    expect(await screen.findByText(/no bars stored/i)).toBeInTheDocument();
  });
});
