import { screen, waitFor, within } from "@testing-library/react";
import { App } from "./../App";
import { drawn, resetDrawn } from "../test/chartStub";
import * as fx from "../test/fixtures";
import { mockApi, renderAt } from "../test/mockApi";

beforeEach(resetDrawn);

const routes = {
  "GET /api/runs": { body: [fx.run] },
  "GET /api/overview": { body: fx.overview },
  "GET /api/equity": { body: fx.equity },
};

describe("Overview page", () => {
  it("shows balance, equity and unrealised P&L", async () => {
    mockApi(routes);
    renderAt(<App />);
    expect(await screen.findByTestId("balance")).toHaveTextContent("10,050.00");
    expect(screen.getByTestId("equity")).toHaveTextContent("10,080.50");
    expect(screen.getByTestId("unrealised")).toHaveTextContent("+30.50");
  });

  it("shows three limit gauges with used against allowed", async () => {
    mockApi(routes);
    renderAt(<App />);
    const day = await screen.findByRole("meter", { name: /daily loss/i });
    expect(day).toHaveAttribute("aria-valuenow", "10");
    expect(day).toHaveAttribute("aria-valuemax", "100");
    expect(screen.getByRole("meter", { name: /weekly loss/i })).toHaveAttribute("aria-valuenow", "0");
    expect(screen.getByRole("meter", { name: /drawdown/i })).toHaveAttribute("aria-valuenow", "5.9");
    const text = screen.getByTestId("gauge-day").textContent;
    expect(text).toContain("10% of the limit used");
    expect(text).toContain("2% allowed");
  });

  it("lists open positions with stop, but no per-position P&L", async () => {
    mockApi(routes);
    renderAt(<App />);
    const table = await screen.findByRole("table", { name: /open positions/i });
    const row = within(table).getByText("EURUSD").closest("tr");
    expect(row).not.toBeNull();
    expect(row).toHaveTextContent("1.09500");
    expect(within(table).queryByText(/p&l/i)).not.toBeInTheDocument();
  });

  it("shows the last bar processed", async () => {
    mockApi(routes);
    renderAt(<App />);
    expect(await screen.findByTestId("last-bar")).toHaveTextContent("2024-01-05");
  });

  it("draws the equity curve with a drawdown pane", async () => {
    mockApi(routes);
    renderAt(<App />);
    await screen.findByTestId("balance");
    await waitFor(() => {
      expect(drawn.series.length).toBeGreaterThan(0);
    });
    const equityLine = drawn.series.find((s) => s.pane === 0);
    const drawdown = drawn.series.find((s) => s.pane === 1);
    expect(equityLine?.data).toHaveLength(3);
    expect(drawdown?.data).toHaveLength(3);
    // third point: 10040 against a 10100 peak
    expect(drawdown?.data[2]).toMatchObject({ value: expect.closeTo(-0.594, 2) as number });
  });

  it("shows empty states on a fresh run", async () => {
    mockApi({
      ...routes,
      "GET /api/overview": { body: fx.emptyOverview },
      "GET /api/equity": { body: fx.emptyEquity },
    });
    renderAt(<App />);
    expect(await screen.findByText(/no equity marks yet/i)).toBeInTheDocument();
    expect(screen.getByText(/no open positions/i)).toBeInTheDocument();
    expect(screen.getByTestId("last-bar")).toHaveTextContent("none yet");
    expect(drawn.charts).toBe(0);
  });

  it("shows an error when the equity request fails", async () => {
    mockApi({ ...routes, "GET /api/equity": { status: 500, body: { detail: "db locked" } } });
    renderAt(<App />);
    expect(await screen.findByText(/db locked/)).toBeInTheDocument();
  });
});
