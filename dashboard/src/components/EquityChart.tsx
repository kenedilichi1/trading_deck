import { AreaSeries, createChart, LineSeries, type UTCTimestamp } from "lightweight-charts";
import { useEffect, useRef } from "react";
import type { EquityCurve } from "../api/types";
import { chartColors, chartOptions, onThemeChange } from "./chartTheme";

const seconds = (iso: string) => (Date.parse(iso) / 1000) as UTCTimestamp;

/** Percent below the running peak at each point (0 or negative). */
export function drawdownSeries(points: EquityCurve["points"]): { time: UTCTimestamp; value: number }[] {
  let peak = Number.NEGATIVE_INFINITY;
  return points.map((p) => {
    const equity = Number(p.equity);
    peak = Math.max(peak, equity);
    return { time: seconds(p.time), value: peak > 0 ? ((equity - peak) / peak) * 100 : 0 };
  });
}

/** Equity as a line; drawdown below it as red shading in its own pane. */
export function EquityChart({ points }: { points: EquityCurve["points"] }) {
  const host = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const element = host.current;
    if (element === null) return;
    const chart = createChart(element, { ...chartOptions(), height: 380 });
    const colors = chartColors();
    const equity = chart.addSeries(LineSeries, { color: colors.accent, lineWidth: 2 });
    equity.setData(points.map((p) => ({ time: seconds(p.time), value: Number(p.equity) })));
    const drawdown = chart.addSeries(
      AreaSeries,
      {
        lineColor: colors.down,
        topColor: `${colors.down}33`,
        bottomColor: `${colors.down}88`,
        invertFilledArea: true,
        priceFormat: { type: "custom", formatter: (v: number) => `${v.toFixed(2)}%` },
      },
      1,
    );
    drawdown.setData(drawdownSeries(points));
    chart.timeScale().fitContent();
    const stopWatching = onThemeChange(() => {
      chart.applyOptions(chartOptions());
    });
    return () => {
      stopWatching();
      chart.remove();
    };
  }, [points]);

  return <div ref={host} className="chart" role="img" aria-label="Equity curve with drawdown" />;
}
