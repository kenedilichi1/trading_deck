import {
  CandlestickSeries,
  createChart,
  createSeriesMarkers,
  HistogramSeries,
  LineSeries,
  LineStyle,
  type IChartApi,
  type IPriceLine,
  type ISeriesApi,
  type ISeriesMarkersPluginApi,
  type MouseEventParams,
  type SeriesMarker,
  type Time,
  type UTCTimestamp,
} from "lightweight-charts";
import { useEffect, useMemo, useRef, useState } from "react";
import type { BarsView } from "../api/types";
import { chartColors, chartOptions, onThemeChange } from "./chartTheme";

export interface ChartMarker {
  time: string;
  position: "aboveBar" | "belowBar";
  shape: "arrowUp" | "arrowDown" | "circle";
  color: string;
  text: string;
}

export interface SessionBand {
  time: string;
  value: number;
  color: string;
}

export interface ChartLine {
  price: string;
  title: string;
  color: string;
}

export interface ChartOverlay {
  id: string;
  label: string;
  color: string;
  points: { time: string; value: number }[];
  lineStyle?: "solid" | "dashed" | "dotted";
  lineWidth?: 1 | 2 | 3 | 4;
}

interface OhlcReadout {
  open: number;
  high: number;
  low: number;
  close: number;
}

const seconds = (iso: string) => (Date.parse(iso) / 1000) as UTCTimestamp;

const priceFormatFor = (precision: number) => ({
  type: "price" as const,
  precision,
  minMove: Number((10 ** -precision).toFixed(precision)),
});

const styleFor = (style: ChartOverlay["lineStyle"]) => {
  if (style === "dashed") return LineStyle.Dashed;
  if (style === "dotted") return LineStyle.Dotted;
  return LineStyle.Solid;
};

/** Responsive candle chart with persistent lifecycle, price precision, OHLC legend, and overlays. */
export function CandleChart(props: {
  bars: BarsView["bars"];
  markers?: ChartMarker[];
  lines?: ChartLine[];
  overlays?: ChartOverlay[];
  /** Background columns that shade trading sessions: one coloured column per bar. */
  sessions?: SessionBand[];
  precision?: number;
  height?: number;
  title?: string;
  label: string;
}) {
  const {
    bars,
    markers,
    lines,
    overlays,
    sessions,
    precision = 5,
    height = 380,
    title,
    label,
  } = props;
  const host = useRef<HTMLDivElement>(null);
  const chartRef = useRef<IChartApi | null>(null);
  const seriesRef = useRef<ISeriesApi<"Candlestick"> | null>(null);
  const markersRef = useRef<ISeriesMarkersPluginApi<Time> | null>(null);
  const priceLinesRef = useRef<IPriceLine[]>([]);
  const overlaySeriesRef = useRef<ISeriesApi<"Line">[]>([]);
  const sessionSeriesRef = useRef<ISeriesApi<"Histogram"> | null>(null);
  const hasFittedRef = useRef(false);
  const [expanded, setExpanded] = useState(false);
  const [hovered, setHovered] = useState<OhlcReadout | null>(null);

  const effectiveHeight = expanded ? Math.max(height, 620) : height;

  const latestBar = useMemo<OhlcReadout | null>(() => {
    const last = bars.at(-1);
    if (!last) return null;
    return {
      open: Number(last.open),
      high: Number(last.high),
      low: Number(last.low),
      close: Number(last.close),
    };
  }, [bars]);

  const readout = hovered ?? latestBar;

  // 1. Create the chart once; sync theme colors and responsive sizing in place.
  useEffect(() => {
    const element = host.current;
    if (element === null) return;
    const colors = chartColors();
    const chart = createChart(element, {
      ...chartOptions(),
      height: effectiveHeight,
    });
    const series = chart.addSeries(CandlestickSeries, {
      upColor: colors.up,
      downColor: colors.down,
      wickUpColor: colors.up,
      wickDownColor: colors.down,
      borderVisible: false,
      priceFormat: priceFormatFor(precision),
    });
    const markerApi = createSeriesMarkers(series, []);

    const onCrosshair = (param: MouseEventParams) => {
      const point = param.seriesData.get(series) as OhlcReadout | undefined;
      if (point && typeof point.open === "number") {
        setHovered({
          open: point.open,
          high: point.high,
          low: point.low,
          close: point.close,
        });
      } else {
        setHovered(null);
      }
    };
    chart.subscribeCrosshairMove(onCrosshair);

    const stopWatchingTheme = onThemeChange(() => {
      const next = chartColors();
      chart.applyOptions(chartOptions());
      series.applyOptions({
        upColor: next.up,
        downColor: next.down,
        wickUpColor: next.up,
        wickDownColor: next.down,
      });
    });

    const resizeObserver =
      typeof ResizeObserver === "function"
        ? new ResizeObserver((entries) => {
            const width = entries[0]?.contentRect.width;
            if (width && width > 0) {
              chart.applyOptions({ width });
            }
          })
        : null;
    resizeObserver?.observe(element);

    chartRef.current = chart;
    seriesRef.current = series;
    markersRef.current = markerApi;

    return () => {
      resizeObserver?.disconnect();
      stopWatchingTheme();
      chart.unsubscribeCrosshairMove(onCrosshair);
      priceLinesRef.current = [];
      overlaySeriesRef.current = [];
      sessionSeriesRef.current = null;
      markersRef.current = null;
      seriesRef.current = null;
      chartRef.current = null;
      hasFittedRef.current = false;
      chart.remove();
    };
    // Intentionally mount-only so updates never wipe zoom/scroll state.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // 2. Keep height in sync when expanded/collapsed.
  useEffect(() => {
    chartRef.current?.applyOptions({ height: effectiveHeight });
  }, [effectiveHeight]);

  // 3. Keep instrument price precision in sync.
  useEffect(() => {
    seriesRef.current?.applyOptions({ priceFormat: priceFormatFor(precision) });
  }, [precision]);

  // 4. Update candle data; fitContent only on first non-empty load.
  useEffect(() => {
    const series = seriesRef.current;
    const chart = chartRef.current;
    if (!series || !chart) return;
    series.setData(
      bars.map((b) => ({
        time: seconds(b.time),
        open: Number(b.open),
        high: Number(b.high),
        low: Number(b.low),
        close: Number(b.close),
      })),
    );
    if (!hasFittedRef.current && bars.length > 0) {
      chart.timeScale().fitContent();
      hasFittedRef.current = true;
    }
  }, [bars]);

  // 5. Update markers in place.
  useEffect(() => {
    const api = markersRef.current;
    if (!api) return;
    const drawn: SeriesMarker<UTCTimestamp>[] = (markers ?? [])
      .map((m) => ({
        time: seconds(m.time),
        position: m.position,
        shape: m.shape,
        color: m.color,
        text: m.text,
      }))
      .sort((a, b) => a.time - b.time);
    api.setMarkers(drawn);
  }, [markers]);

  // 6. Replace horizontal price lines (stop, target) cleanly.
  useEffect(() => {
    const series = seriesRef.current;
    if (!series) return;
    for (const prev of priceLinesRef.current) {
      series.removePriceLine(prev);
    }
    priceLinesRef.current = (lines ?? []).map((line) =>
      series.createPriceLine({
        price: Number(line.price),
        title: line.title,
        color: line.color,
        lineStyle: LineStyle.Dashed,
        lineWidth: 1,
        axisLabelVisible: true,
      }),
    );
  }, [lines]);

  // 7. Render optional strategy overlay line series.
  useEffect(() => {
    const chart = chartRef.current;
    if (!chart) return;
    for (const prev of overlaySeriesRef.current) {
      chart.removeSeries(prev);
    }
    overlaySeriesRef.current = (overlays ?? []).map((overlay) => {
      const lineSeries = chart.addSeries(LineSeries, {
        color: overlay.color,
        lineStyle: styleFor(overlay.lineStyle),
        lineWidth: overlay.lineWidth ?? 2,
        priceLineVisible: false,
        lastValueVisible: false,
        title: overlay.label,
      });
      lineSeries.setData(
        overlay.points.map((pt) => ({
          time: seconds(pt.time),
          value: pt.value,
        })),
      );
      return lineSeries;
    });
  }, [overlays]);

  // 8. Shade trading sessions behind the candles (an invisible scale that always spans the full height).
  useEffect(() => {
    const chart = chartRef.current;
    if (!chart) return;
    if (sessionSeriesRef.current) {
      chart.removeSeries(sessionSeriesRef.current);
      sessionSeriesRef.current = null;
    }
    if (!sessions || sessions.length === 0) return;
    const series = chart.addSeries(HistogramSeries, {
      priceScaleId: "sessions",
      priceLineVisible: false,
      lastValueVisible: false,
    });
    chart
      .priceScale("sessions")
      .applyOptions({ scaleMargins: { top: 0, bottom: 0 }, visible: false });
    series.setData(
      sessions.map((b) => ({
        time: seconds(b.time),
        value: b.value,
        color: b.color,
      })),
    );
    sessionSeriesRef.current = series;
  }, [sessions]);

  return (
    <div className="candle-chart-shell">
      <div
        className="candle-chart-toolbar"
        style={{
          display: "flex",
          flexWrap: "wrap",
          alignItems: "center",
          justifyContent: "space-between",
          gap: "0.5rem",
          fontSize: "0.8rem",
          marginBottom: "0.35rem",
        }}
      >
        <div
          style={{
            display: "flex",
            flexWrap: "wrap",
            gap: "0.75rem",
            alignItems: "center",
          }}
        >
          {title ? <strong>{title}</strong> : null}
          {readout ? (
            <span style={{ fontVariantNumeric: "tabular-nums", opacity: 0.85 }}>
              O {readout.open.toFixed(precision)} · H{" "}
              {readout.high.toFixed(precision)} · L{" "}
              {readout.low.toFixed(precision)} · C{" "}
              {readout.close.toFixed(precision)}
            </span>
          ) : null}
          {overlays && overlays.length > 0 ? (
            <span
              style={{
                display: "inline-flex",
                gap: "0.5rem",
                flexWrap: "wrap",
              }}
            >
              {overlays.map((o) => (
                <span key={o.id} style={{ color: o.color, fontWeight: 500 }}>
                  ● {o.label}
                </span>
              ))}
            </span>
          ) : null}
        </div>
        <button
          type="button"
          className="ghost-button"
          onClick={() => {
            setExpanded((prev) => !prev);
          }}
          aria-label={expanded ? "Collapse chart" : "Expand chart"}
        >
          {expanded ? "Collapse" : "Expand"}
        </button>
      </div>
      <div
        ref={host}
        className="chart"
        role="img"
        aria-label={label}
        style={{ width: "100%", height: effectiveHeight }}
      />
    </div>
  );
}
