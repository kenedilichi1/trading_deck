import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";
import { CandleChart } from "@/components/CandleChart";
import type { ChartLine, ChartMarker, ChartOverlay } from "@/types/chart";
import { drawn, resetDrawn } from "@tests/support/chartStub";

const BARS = [
  {
    time: "2026-12-01T10:00:00Z",
    open: "1.10000",
    high: "1.10200",
    low: "1.09900",
    close: "1.10150",
    volume: 100,
  },
  {
    time: "2026-12-01T10:15:00Z",
    open: "1.10150",
    high: "1.10300",
    low: "1.10100",
    close: "1.10250",
    volume: 120,
  },
];

describe("CandleChart", () => {
  beforeEach(() => {
    resetDrawn();
  });

  it("creates the chart once and updates markers/lines without recreating it", () => {
    const { rerender } = render(<CandleChart bars={BARS} label="EURUSD chart" />);
    expect(drawn.charts).toBe(1);
    expect(drawn.removedCharts).toBe(0);

    const markers: ChartMarker[] = [
      {
        time: "2026-12-01T10:15:00Z",
        position: "belowBar",
        shape: "arrowUp",
        color: "#15803d",
        text: "BUY",
      },
    ];
    const lines: ChartLine[] = [{ price: "1.09800", title: "Stop", color: "#b91c1c" }];

    rerender(<CandleChart bars={BARS} markers={markers} lines={lines} label="EURUSD chart" />);
    expect(drawn.charts).toBe(1);
    expect(drawn.removedCharts).toBe(0);
    expect(drawn.series[0]?.markers).toHaveLength(1);
    expect(drawn.series[0]?.priceLines).toHaveLength(1);

    // Replacing lines removes the old price line cleanly before adding the new one.
    rerender(
      <CandleChart
        bars={BARS}
        markers={markers}
        lines={[{ price: "1.10000", title: "Tight stop", color: "#b91c1c" }]}
        label="EURUSD chart"
      />,
    );
    expect(drawn.charts).toBe(1);
    expect(drawn.series[0]?.removedPriceLines).toBe(1);
    expect(drawn.series[0]?.priceLines[0]?.title).toBe("Tight stop");
  });

  it("applies instrument priceFormat precision (EURUSD 5 digits, JPY 3 digits)", () => {
    const { rerender } = render(<CandleChart bars={BARS} precision={5} label="EURUSD" />);
    expect(drawn.series[0]?.options).toMatchObject({
      priceFormat: { type: "price", precision: 5, minMove: 0.00001 },
    });

    rerender(<CandleChart bars={BARS} precision={3} label="USDJPY" />);
    expect(drawn.charts).toBe(1);
    expect(drawn.series[0]?.appliedOptions.at(-1)).toMatchObject({
      priceFormat: { type: "price", precision: 3, minMove: 0.001 },
    });
  });

  it("renders OHLC legend from the latest bar and toggles expand height", () => {
    render(<CandleChart bars={BARS} precision={5} label="EURUSD chart" />);
    expect(screen.getByText(/O 1\.10150/)).toBeInTheDocument();
    expect(screen.getByText(/C 1\.10250/)).toBeInTheDocument();

    const expand = screen.getByRole("button", { name: /Expand chart/i });
    fireEvent.click(expand);
    expect(screen.getByRole("button", { name: /Collapse chart/i })).toBeInTheDocument();
  });

  it("renders optional strategy overlay line series", () => {
    const overlays: ChartOverlay[] = [
      {
        id: "ema20",
        label: "EMA 20",
        color: "#2563eb",
        points: [
          { time: "2026-12-01T10:00:00Z", value: 1.1008 },
          { time: "2026-12-01T10:15:00Z", value: 1.1014 },
        ],
      },
    ];
    render(<CandleChart bars={BARS} overlays={overlays} label="Strategy chart" />);
    expect(drawn.series.filter((s) => s.kind === "line")).toHaveLength(1);
    expect(drawn.series[1]?.data).toHaveLength(2);
  });

  it("draws session bands as one background shape behind the candles (not one thin column per bar)", () => {
    const sessions = [
      { time: "2026-12-01T10:00:00Z", value: 1, color: "rgba(250, 176, 5, 0.10)" },
      { time: "2026-12-01T10:15:00Z", value: 1, color: "transparent" },
    ];
    render(<CandleChart bars={BARS} sessions={sessions} label="EURUSD chart" />);
    const candles = drawn.series.find((x) => x.kind === "candlestick");
    expect(candles?.primitives).toHaveLength(1);
    expect(drawn.series.some((x) => x.kind === "histogram")).toBe(false);
  });

  it("draws no session series when there are no bands", () => {
    render(<CandleChart bars={BARS} label="EURUSD chart" />);
    expect(drawn.series.some((x) => x.kind === "histogram")).toBe(false);
    expect(drawn.series.find((x) => x.kind === "candlestick")?.primitives).toHaveLength(0);
  });
});
