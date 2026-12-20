/** A recording stand-in for lightweight-charts: tests read what the app drew from `drawn`. */

export interface SeriesRecord {
  kind: string;
  pane: number;
  data: unknown[];
  markers: unknown[];
  priceLines: { price: number; title?: string }[];
}

export const drawn: { charts: number; series: SeriesRecord[] } = { charts: 0, series: [] };

export function resetDrawn(): void {
  drawn.charts = 0;
  drawn.series = [];
}

export const CandlestickSeries = { kind: "candlestick" };
export const AreaSeries = { kind: "area" };
export const LineSeries = { kind: "line" };
export const ColorType = { Solid: "solid" };
export const LineStyle = { Solid: 0, Dotted: 1, Dashed: 2 };

export function createChart(): unknown {
  drawn.charts += 1;
  return {
    addSeries(definition: { kind: string }, _options?: unknown, pane = 0) {
      const record: SeriesRecord = {
        kind: definition.kind,
        pane,
        data: [],
        markers: [],
        priceLines: [],
      };
      drawn.series.push(record);
      return {
        record,
        setData(data: unknown[]) {
          record.data = data;
        },
        createPriceLine(line: { price: number; title?: string }) {
          record.priceLines.push(line);
        },
      };
    },
    timeScale: () => ({ fitContent() {} }),
    applyOptions() {},
    remove() {},
  };
}

export function createSeriesMarkers(
  series: { record: SeriesRecord },
  markers: unknown[],
): { setMarkers(m: unknown[]): void } {
  series.record.markers = markers;
  return {
    setMarkers(m: unknown[]) {
      series.record.markers = m;
    },
  };
}
