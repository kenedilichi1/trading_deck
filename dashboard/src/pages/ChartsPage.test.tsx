import { MantineProvider } from "@mantine/core";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { api, type ChartBarsView } from "../api/client";
import { drawn, resetDrawn } from "../test/chartStub";
import { ChartsPage } from "./ChartsPage";

const SAMPLE_VIEW: ChartBarsView = {
  symbol: "EURUSD",
  timeframe: "H1",
  precision: 5,
  strategy: "ema_crossover",
  bars: [
    {
      time: "2026-12-01T10:00:00Z",
      open: "1.10000",
      high: "1.10200",
      low: "1.09900",
      close: "1.10150",
      volume: 100,
    },
    {
      time: "2026-12-01T11:00:00Z",
      open: "1.10150",
      high: "1.10300",
      low: "1.10100",
      close: "1.10250",
      volume: 120,
    },
  ],
  overlays: [
    {
      id: "ema_20",
      label: "EMA 20",
      color: "#2563eb",
      line_style: "solid",
      line_width: 2,
      points: [
        { time: "2026-12-01T10:00:00Z", value: 1.1008 },
        { time: "2026-12-01T11:00:00Z", value: 1.1015 },
      ],
    },
  ],
  available_pairs: ["EURUSD"],
  available_strategies: [
    {
      name: "ema_crossover",
      group: "baseline",
      timeframe: "H4",
      source: "Classic EMA crossover",
      summary: "Entry: ma_cross · Filters: trend_filter",
    },
  ],
  warnings: [],
};

function renderPage() {
  return render(
    <MantineProvider>
      <MemoryRouter>
        <ChartsPage defaultMode="stored" />
      </MemoryRouter>
    </MantineProvider>,
  );
}

describe("ChartsPage", () => {
  beforeEach(() => {
    resetDrawn();
    vi.restoreAllMocks();
  });

  it("renders candles and overlay series from the charts API", async () => {
    vi.spyOn(api, "chartBars").mockResolvedValue(SAMPLE_VIEW);
    renderPage();

    await waitFor(() => {
      expect(screen.getByText(/EURUSD · H1 · ema_crossover/)).toBeInTheDocument();
    });
    expect(screen.getByText(/EMA 20/)).toBeInTheDocument();
    expect(drawn.charts).toBe(1);
    expect(drawn.series.filter((s) => s.kind === "line")).toHaveLength(1);
  });

  it("shows a friendly Market data button when no bars are stored", async () => {
    vi.spyOn(api, "chartBars").mockResolvedValue({
      ...SAMPLE_VIEW,
      bars: [],
      overlays: [],
      strategy: null,
      warnings: ["No EURUSD H1 bars stored yet. Open Market data to fetch or rebuild bars."],
    });
    renderPage();

    await waitFor(() => {
      expect(screen.getByText(/No EURUSD H1 bars stored yet/)).toBeInTheDocument();
    });
    expect(screen.getByRole("button", { name: "Open Market data" })).toBeInTheDocument();
  });

  it("supports replay playback reset, step forward, and play/pause without recreating the chart", async () => {
    const fourBars = [
      ...SAMPLE_VIEW.bars,
      {
        time: "2026-12-01T12:00:00Z",
        open: "1.10250",
        high: "1.10400",
        low: "1.10200",
        close: "1.10350",
        volume: 130,
      },
      {
        time: "2026-12-01T13:00:00Z",
        open: "1.10350",
        high: "1.10500",
        low: "1.10300",
        close: "1.10420",
        volume: 140,
      },
    ];
    vi.spyOn(api, "chartBars").mockResolvedValue({ ...SAMPLE_VIEW, bars: fourBars });
    renderPage();

    await waitFor(() => {
      expect(screen.getByText(/Bar 4 \/ 4/)).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole("button", { name: "Reset replay" }));
    expect(screen.getByText(/Bar 1 \/ 4/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Step forward" }));
    expect(screen.getByText(/Bar 2 \/ 4/)).toBeInTheDocument();

    // Chart instance is never destroyed during replay stepping.
    expect(drawn.charts).toBe(1);
    expect(drawn.removedCharts).toBe(0);

    fireEvent.click(screen.getByRole("button", { name: "Play replay" }));
    expect(screen.getByRole("button", { name: "Pause replay" })).toBeInTheDocument();
  });

  it("renders signal markers and lets the user toggle them off", async () => {
    vi.spyOn(api, "chartBars").mockResolvedValue({
      ...SAMPLE_VIEW,
      markers: [
        {
          time: "2026-12-01T11:00:00Z",
          position: "belowBar",
          shape: "arrowUp",
          color: "#15803d",
          text: "BUY",
        },
      ],
    });
    renderPage();

    await waitFor(() => {
      expect(drawn.series[0]?.markers).toHaveLength(1);
    });

    fireEvent.click(screen.getByRole("switch", { name: "Show signals" }));
    await waitFor(() => {
      expect(drawn.series[0]?.markers).toHaveLength(0);
    });
  });
});
