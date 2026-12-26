import { MantineProvider } from "@mantine/core";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Outlet, Route, Routes } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { api } from "@/api/client";
import type { ChartBarsView, LiveChartView } from "@/types/charts";
import { drawn, resetDrawn } from "@tests/support/chartStub";
import type { CalendarEventView } from "@/types/api";
import { overview } from "@tests/support/fixtures";
import { ChartsPage } from "@/pages/ChartsPage";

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

  describe("trading sessions, news events, positions and shortcuts", () => {
    const highEvent: CalendarEventView = {
      event_id: "c1",
      source: "official_schedule",
      currency: "USD",
      title: "Non-Farm Payrolls",
      impact: "high",
      scheduled_at: "2026-12-01T10:30:00Z",
      actual: null,
      forecast: null,
      previous: null,
      unit: "K",
      in_blackout: false,
    };

    it("shades the trading sessions by default and lets the owner switch it off", async () => {
      vi.spyOn(api, "chartBars").mockResolvedValue(SAMPLE_VIEW);
      renderPage();
      await waitFor(() => {
        expect(drawn.series.some((x) => x.kind === "candlestick" && x.primitives.length === 1)).toBe(true);
      });
      const before = drawn.series.reduce((n, x) => n + x.detachedPrimitives, 0);
      fireEvent.click(screen.getByRole("switch", { name: "Show trading sessions" }));
      await waitFor(() => {
        expect(drawn.series.reduce((n, x) => n + x.detachedPrimitives, 0)).toBeGreaterThan(before);
      });
    });

    it("marks news events on the bar they happened, coloured by severity", async () => {
      vi.spyOn(api, "chartBars").mockResolvedValue(SAMPLE_VIEW);
      vi.spyOn(api, "intelligenceCalendar").mockResolvedValue({ events: [highEvent] });
      vi.spyOn(api, "intelligenceNews").mockResolvedValue({ items: [] });
      renderPage();
      await waitFor(() => {
        const marks = drawn.series[0]?.markers as { text: string; color: string; time: number }[];
        expect(marks).toHaveLength(1);
        expect(marks[0]?.text).toBe("!! USD");
        expect(screen.getByTestId("chart-events")).toHaveTextContent("Non-Farm Payrolls");
        expect(marks[0]?.color).toBe("#e03131");
      });
      fireEvent.click(screen.getByRole("switch", { name: "Show news events" }));
      await waitFor(() => {
        expect(drawn.series[0]?.markers).toHaveLength(0);
      });
    });

    it("switches timeframe with the number keys, but not while typing", async () => {
      const user = userEvent.setup();
      const spy = vi.spyOn(api, "chartBars").mockResolvedValue(SAMPLE_VIEW);
      renderPage();
      await waitFor(() => {
        expect(spy).toHaveBeenCalledTimes(1);
      });
      await user.keyboard("3");
      await waitFor(() => {
        expect(spy).toHaveBeenLastCalledWith(expect.objectContaining({ timeframe: "H4" }));
      });
      const calls = spy.mock.calls.length;
      const box = document.createElement("input");
      document.body.appendChild(box);
      box.focus();
      await user.keyboard("1");
      expect(spy.mock.calls.length).toBe(calls);
      box.remove();
    });

    it("draws the entry and stop of an open trade on that pair's chart", async () => {
      vi.spyOn(api, "chartBars").mockResolvedValue(SAMPLE_VIEW);
      render(
        <MantineProvider>
          <MemoryRouter>
            <Routes>
              <Route
                element={
                  <Outlet context={{ overview, run: "r", overviewUpdatedAt: null }} />
                }
              >
                <Route index element={<ChartsPage defaultMode="stored" />} />
              </Route>
            </Routes>
          </MemoryRouter>
        </MantineProvider>,
      );
      await waitFor(() => {
        const titles = (drawn.series[0]?.priceLines ?? []).map((l) => l.title);
        expect(titles).toEqual(expect.arrayContaining(["Entry", "Stop-loss"]));
      });
    });

    it("shows the pair and how current the price is in the header", async () => {
      vi.spyOn(api, "chartBars").mockResolvedValue(SAMPLE_VIEW);
      renderPage();
      expect(await screen.findByRole("heading", { level: 1, name: /EUR\/USD/ })).toBeInTheDocument();
      expect(await screen.findByTestId("freshness")).toBeInTheDocument();
    });
  });

  describe("how current the newest price is", () => {
    const LIVE_VIEW: LiveChartView = {
      symbol: "EURUSD",
      timeframe: "M15",
      precision: 5,
      source: "ctrader_demo",
      strategy: null,
      bars: [
        {
          time: "2026-12-24T20:30:00Z",
          open: "1.07063",
          high: "1.07067",
          low: "1.07037",
          close: "1.07061",
          volume: 10,
        },
        {
          time: "2026-12-24T20:45:00Z",
          open: "1.07033",
          high: "1.07033",
          low: "1.07033",
          close: "1.07033",
          volume: 1,
        },
      ],
      overlays: [],
      oldest_time: "2026-12-24T20:30:00Z",
      newest_time: "2026-12-24T20:45:00Z",
      available_pairs: ["EURUSD"],
      available_strategies: [],
      warnings: [],
    };

    function renderLive() {
      return render(
        <MantineProvider>
          <MemoryRouter>
            <ChartsPage defaultMode="live" />
          </MemoryRouter>
        </MantineProvider>,
      );
    }

    it("says where stored history ends when it is not current", async () => {
      vi.spyOn(Date, "now").mockReturnValue(Date.parse("2026-12-26T08:29:00Z"));
      vi.spyOn(api, "chartBars").mockResolvedValue(SAMPLE_VIEW);
      renderPage();

      const note = await screen.findByTestId("freshness");
      expect(note).toHaveAttribute("data-level", "stale");
      expect(note).toHaveTextContent("Stored history ends 1 Dec 2026 (24 days ago)");
      expect(note).toHaveTextContent("not the current price");
    });

    it("says the market is closed at the weekend instead of passing off an old bar as live", async () => {
      vi.spyOn(Date, "now").mockReturnValue(Date.parse("2026-12-26T08:29:00Z"));
      vi.spyOn(api, "liveChartBars").mockResolvedValue(LIVE_VIEW);
      renderLive();

      const note = await screen.findByTestId("freshness");
      expect(note).toHaveAttribute("data-level", "closed");
      expect(note).toHaveTextContent("Market closed for the weekend");
      expect(note).toHaveTextContent("24 Dec 20:45 UTC");
    });

    it("warns on a weekday when the feed has stopped", async () => {
      vi.spyOn(Date, "now").mockReturnValue(Date.parse("2026-12-22T10:20:00Z"));
      vi.spyOn(api, "liveChartBars").mockResolvedValue({
        ...LIVE_VIEW,
        newest_time: "2026-12-21T09:00:00Z",
        bars: LIVE_VIEW.bars.map((b, i) => ({ ...b, time: `2026-12-21T0${8 + i}:00:00Z` })),
      });
      renderLive();

      const note = await screen.findByTestId("freshness");
      expect(note).toHaveAttribute("data-level", "stale");
      expect(note).toHaveTextContent("no newer bars from the broker yet");
    });

    it("keeps quiet but shows the time when the bar is current", async () => {
      vi.spyOn(Date, "now").mockReturnValue(Date.parse("2026-12-22T10:20:00Z"));
      vi.spyOn(api, "liveChartBars").mockResolvedValue({
        ...LIVE_VIEW,
        bars: LIVE_VIEW.bars.map((b, i) => ({ ...b, time: `2026-12-22T10:${i === 0 ? "00" : "15"}:00Z` })),
      });
      renderLive();

      const note = await screen.findByTestId("freshness");
      expect(note).toHaveAttribute("data-level", "fresh");
      expect(note).toHaveTextContent("Last bar 22 Dec 10:15 UTC");
    });
  });
});
