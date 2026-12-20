import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { App } from "../App";
import { drawn, resetDrawn } from "../test/chartStub";
import * as fx from "../test/fixtures";
import { mockApi, renderAt } from "../test/mockApi";

beforeEach(resetDrawn);

const base = {
  "GET /api/runs": { body: [fx.run] },
  "GET /api/overview": { body: fx.overview },
};
const at = (path: string) => `${path}?run=${encodeURIComponent(fx.RUN_ID)}`;

describe("Decisions list", () => {
  it("shows each decision with outcome, strategy, reasons and order status", async () => {
    mockApi({ ...base, "GET /api/decisions": { body: fx.decisionsPage } });
    renderAt(<App />, at("/decisions"));
    const table = await screen.findByRole("table", { name: /decisions/i });
    const rows = within(table).getAllByRole("row");
    expect(rows).toHaveLength(3); // header + 2
    expect(rows[1]).toHaveTextContent("ema_cross");
    expect(rows[1]).toHaveTextContent("taken");
    expect(rows[1]).toHaveTextContent("filled");
    expect(rows[2]).toHaveTextContent("blocked by risk");
    expect(rows[2]).toHaveTextContent("daily loss limit reached");
  });

  it("links each row to its detail view", async () => {
    mockApi({ ...base, "GET /api/decisions": { body: fx.decisionsPage } });
    renderAt(<App />, at("/decisions"));
    const link = await screen.findByRole("link", { name: /ema_cross/ });
    expect(link.getAttribute("href")).toContain("/decisions/d1");
    expect(link.getAttribute("href")).toContain("run=");
  });

  it("filters by outcome, strategy and date", async () => {
    const calls = mockApi({ ...base, "GET /api/decisions": { body: fx.decisionsPage } });
    renderAt(<App />, at("/decisions"));
    await screen.findByRole("table", { name: /decisions/i });
    await userEvent.selectOptions(screen.getByLabelText("Outcome"), "blocked_by_risk");
    await userEvent.type(screen.getByLabelText("Strategy"), "breakout");
    await userEvent.type(screen.getByLabelText("Since"), "2024-01-02");
    await userEvent.click(screen.getByRole("button", { name: "Apply filters" }));
    await waitFor(() => {
      const last = calls.filter((c) => c.url.pathname === "/api/decisions").at(-1);
      expect(last?.url.searchParams.get("outcome")).toBe("blocked_by_risk");
      expect(last?.url.searchParams.get("strategy")).toBe("breakout");
      expect(last?.url.searchParams.get("since")).toBe("2024-01-02T00:00:00Z");
      expect(last?.url.searchParams.get("run")).toBe(fx.RUN_ID);
    });
  });

  it("loads more with the next_before cursor and appends", async () => {
    const calls = mockApi({
      ...base,
      "GET /api/decisions": (call) => ({
        body: call.url.searchParams.get("before") === null ? fx.decisionsPage : fx.decisionsPage2,
      }),
    });
    renderAt(<App />, at("/decisions"));
    await userEvent.click(await screen.findByRole("button", { name: "Load more" }));
    expect(await screen.findByText("rsi_revert")).toBeInTheDocument();
    expect(screen.getByText("ema_cross")).toBeInTheDocument(); // still there
    const second = calls.filter((c) => c.url.pathname === "/api/decisions").at(-1);
    expect(second?.url.searchParams.get("before")).toBe("cursor-2");
    expect(screen.queryByRole("button", { name: "Load more" })).not.toBeInTheDocument();
  });

  it("shows an empty state", async () => {
    mockApi({ ...base, "GET /api/decisions": { body: fx.emptyDecisions } });
    renderAt(<App />, at("/decisions"));
    expect(await screen.findByText(/no decisions/i)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Load more" })).not.toBeInTheDocument();
  });

  it("shows an error state", async () => {
    mockApi({ ...base, "GET /api/decisions": { status: 500, body: { detail: "journal unreadable" } } });
    renderAt(<App />, at("/decisions"));
    expect(await screen.findByText(/journal unreadable/)).toBeInTheDocument();
  });
});

describe("Decision detail", () => {
  const detailRoutes = {
    ...base,
    "GET /api/decisions/d1": { body: fx.decisionDetail },
    "GET /api/bars": { body: fx.bars() },
  };

  it("shows signal, verdict and reasons", async () => {
    mockApi(detailRoutes);
    renderAt(<App />, at("/decisions/d1"));
    const signal = await screen.findByRole("region", { name: "Signal" });
    expect(signal).toHaveTextContent("ema_cross");
    expect(signal).toHaveTextContent("H1");
    expect(signal).toHaveTextContent("1.09500");
    const verdict = screen.getByRole("region", { name: "Risk verdict" });
    expect(verdict).toHaveTextContent("taken");
    expect(verdict).toHaveTextContent("within limits");
  });

  it("says bull and bear cases are available from M4 when empty", async () => {
    mockApi(detailRoutes);
    renderAt(<App />, at("/decisions/d1"));
    const bull = await screen.findByRole("region", { name: "Bull case" });
    const bear = screen.getByRole("region", { name: "Bear case" });
    expect(bull).toHaveTextContent("available from M4");
    expect(bear).toHaveTextContent("available from M4");
  });

  it("shows the bull and bear case when present", async () => {
    mockApi({ ...detailRoutes, "GET /api/decisions/d1": { body: fx.decisionDetailWithCases } });
    renderAt(<App />, at("/decisions/d1"));
    expect(await screen.findByRole("region", { name: "Bull case" })).toHaveTextContent(
      "price above the 200 EMA",
    );
    expect(screen.getByRole("region", { name: "Bear case" })).toHaveTextContent(
      "central bank speaker due",
    );
  });

  it("shows the order intent and its fills", async () => {
    mockApi(detailRoutes);
    renderAt(<App />, at("/decisions/d1"));
    const order = await screen.findByRole("region", { name: "Order" });
    expect(order).toHaveTextContent("filled");
    expect(order).toHaveTextContent("1.09500");
    expect(within(order).getByRole("table", { name: "Fills" })).toHaveTextContent("1.10002");
  });

  it("says no order was placed when there is no intent", async () => {
    mockApi({
      ...detailRoutes,
      "GET /api/decisions/d1": {
        body: { ...fx.decisionDetail, outcome: "blocked_by_risk", intent: null, fills: [] },
      },
    });
    renderAt(<App />, at("/decisions/d1"));
    expect(await screen.findByText(/no order was placed/i)).toBeInTheDocument();
  });

  it("draws candles around the signal from /api/bars", async () => {
    const calls = mockApi(detailRoutes);
    renderAt(<App />, at("/decisions/d1"));
    await waitFor(() => {
      expect(drawn.series.find((s) => s.kind === "candlestick")?.data).toHaveLength(5);
    });
    const bars = calls.find((c) => c.url.pathname === "/api/bars");
    expect(bars?.url.searchParams.get("symbol")).toBe("EURUSD");
    expect(bars?.url.searchParams.get("timeframe")).toBe("H1");
    const start = Date.parse(bars?.url.searchParams.get("start") ?? "");
    const end = Date.parse(bars?.url.searchParams.get("end") ?? "");
    const signal = Date.parse(fx.decisionDetail.time);
    expect(start).toBeLessThan(signal);
    expect(end).toBeGreaterThan(signal);
    const candles = drawn.series.find((s) => s.kind === "candlestick");
    expect(candles?.markers).toHaveLength(1);
    expect(candles?.priceLines.map((l) => l.title)).toContain("stop");
  });

  it("keeps the page when there are no bars", async () => {
    mockApi({ ...detailRoutes, "GET /api/bars": { body: { symbol: "EURUSD", timeframe: "H1", bars: [] } } });
    renderAt(<App />, at("/decisions/d1"));
    expect(await screen.findByText(/no bars stored/i)).toBeInTheDocument();
    expect(screen.getByRole("region", { name: "Signal" })).toBeInTheDocument();
  });

  it("shows an error for an unknown decision", async () => {
    mockApi({ ...base, "GET /api/decisions/zzz": { status: 404, body: { detail: "no such decision" } } });
    renderAt(<App />, at("/decisions/zzz"));
    expect(await screen.findByText(/no such decision/)).toBeInTheDocument();
  });
});
