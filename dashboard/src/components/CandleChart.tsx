import {
  CandlestickSeries,
  createChart,
  createSeriesMarkers,
  LineStyle,
  type SeriesMarker,
  type UTCTimestamp,
} from "lightweight-charts";
import { useEffect, useRef } from "react";
import type { BarsView } from "../api/types";
import { chartColors, chartOptions, onThemeChange } from "./chartTheme";

export interface ChartMarker {
  time: string;
  position: "aboveBar" | "belowBar";
  shape: "arrowUp" | "arrowDown" | "circle";
  color: string;
  text: string;
}

export interface ChartLine {
  price: string;
  title: string;
  color: string;
}

const seconds = (iso: string) => (Date.parse(iso) / 1000) as UTCTimestamp;

/** Candles with optional markers and horizontal price lines (stop, target). */
export function CandleChart(props: {
  bars: BarsView["bars"];
  markers?: ChartMarker[];
  lines?: ChartLine[];
  label: string;
}) {
  const host = useRef<HTMLDivElement>(null);
  const { bars, markers, lines } = props;

  useEffect(() => {
    const element = host.current;
    if (element === null) return;
    const chart = createChart(element, { ...chartOptions(), height: 380 });
    const colors = chartColors();
    const series = chart.addSeries(CandlestickSeries, {
      upColor: colors.up,
      downColor: colors.down,
      wickUpColor: colors.up,
      wickDownColor: colors.down,
      borderVisible: false,
    });
    series.setData(
      bars.map((b) => ({
        time: seconds(b.time),
        open: Number(b.open),
        high: Number(b.high),
        low: Number(b.low),
        close: Number(b.close),
      })),
    );
    for (const line of lines ?? []) {
      series.createPriceLine({
        price: Number(line.price),
        title: line.title,
        color: line.color,
        lineStyle: LineStyle.Dashed,
        lineWidth: 1,
        axisLabelVisible: true,
      });
    }
    const drawn: SeriesMarker<UTCTimestamp>[] = (markers ?? [])
      .map((m) => ({
        time: seconds(m.time),
        position: m.position,
        shape: m.shape,
        color: m.color,
        text: m.text,
      }))
      .sort((a, b) => a.time - b.time);
    createSeriesMarkers(series, drawn);
    chart.timeScale().fitContent();
    const stopWatching = onThemeChange(() => {
      chart.applyOptions(chartOptions());
    });
    return () => {
      stopWatching();
      chart.remove();
    };
  }, [bars, markers, lines]);

  return <div ref={host} className="chart" role="img" aria-label={props.label} />;
}
