import { MantineProvider } from "@mantine/core";
import { render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { api, type ResearchStressResponse } from "../api/client";
import { ResearchLabPage } from "./ResearchLabPage";

const SAMPLE: ResearchStressResponse = {
  symbol: "EURUSD",
  strategy: "london_breakout",
  timeframe: "M15",
  bars_used: 1000,
  available_pairs: ["EURUSD", "GBPUSD"],
  available_strategies: [
    { name: "london_breakout", group: "baseline", timeframe: "M15" },
    { name: "asian_sweep", group: "inbox", timeframe: "M15" },
  ],
  scenarios: [
    {
      name: "baseline",
      label: "Baseline costs",
      slippage_pips: 0.2,
      commission_per_lot: 7.0,
      trades: 24,
      win_rate_pct: 54.2,
      net_return_pct: 3.4,
      expectancy_r: 0.18,
      max_drawdown_pct: 4.1,
      profit_factor: 1.35,
      survives: true,
    },
    {
      name: "news_rollover_shock",
      label: "4x slippage / 2x commission (news/rollover)",
      slippage_pips: 0.8,
      commission_per_lot: 14.0,
      trades: 24,
      win_rate_pct: 45.8,
      net_return_pct: -1.9,
      expectancy_r: -0.09,
      max_drawdown_pct: 6.5,
      profit_factor: 0.82,
      survives: false,
    },
  ],
  monte_carlo: {
    iterations: 200,
    trades: 24,
    median_max_drawdown_pct: 4.2,
    p95_max_drawdown_pct: 7.8,
    worst_max_drawdown_pct: 10.1,
  },
  warnings: [],
};

function renderPage() {
  return render(
    <MantineProvider>
      <MemoryRouter>
        <ResearchLabPage />
      </MemoryRouter>
    </MantineProvider>,
  );
}

describe("ResearchLabPage", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  it("renders cost stress scenarios and Monte Carlo summary", async () => {
    vi.spyOn(api, "researchStress").mockResolvedValue(SAMPLE);
    renderPage();

    await waitFor(() => {
      expect(screen.getByText("Baseline costs")).toBeInTheDocument();
    });
    expect(screen.getAllByText("Survives").length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText("Fails")).toBeInTheDocument();
    expect(screen.getByTestId("mc-median")).toHaveTextContent("4.20%");
    expect(screen.getByTestId("mc-p95")).toHaveTextContent("7.80%");
    expect(screen.getByTestId("mc-worst")).toHaveTextContent("10.10%");
  });

  it("shows warning linking to Market data when no bars exist", async () => {
    vi.spyOn(api, "researchStress").mockResolvedValue({
      ...SAMPLE,
      bars_used: 0,
      scenarios: [],
      monte_carlo: null,
      warnings: ["No EURUSD M15 bars stored yet. Open Market data to fetch or rebuild bars."],
    });
    renderPage();

    await waitFor(() => {
      expect(screen.getByText(/No EURUSD M15 bars stored yet/)).toBeInTheDocument();
    });
    expect(screen.getByRole("button", { name: "Open Market data" })).toBeInTheDocument();
  });
});
