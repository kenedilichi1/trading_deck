

/** A recording stand-in for lightweight-charts: tests read what the app drew from `drawn`. */

export interface SeriesRecord {
  kind: string;
  pane: number;
  options?: unknown;
  appliedOptions: unknown[];
  data: unknown[];
  markers: unknown[];
  priceLines: { price: number; title?: string }[];
  removedPriceLines: number;
  primitives: unknown[];
  detachedPrimitives: number;
}

export const drawn: {
  charts: number;
  removedCharts: number;
  series: SeriesRecord[];
  removedSeries: number;
  crosshairListeners: ((param: unknown) => void)[];
} = {
  charts: 0,
  removedCharts: 0,
  series: [],
  removedSeries: 0,
  crosshairListeners: [],
};

export function resetDrawn(): void {
  drawn.charts = 0;
  drawn.removedCharts = 0;
  drawn.series = [];
  drawn.removedSeries = 0;
  drawn.crosshairListeners = [];
}

export const CandlestickSeries = { kind: "candlestick" };
export const AreaSeries = { kind: "area" };
export const LineSeries = { kind: "line" };
export const HistogramSeries = { kind: "histogram" };
export const ColorType = { Solid: "solid" };
export const LineStyle = { Solid: 0, Dotted: 1, Dashed: 2 };

export function createChart(): unknown {
  drawn.charts += 1;
  return {
    addSeries(definition: { kind: string }, options?: unknown, pane = 0) {
      const record: SeriesRecord = {
        kind: definition.kind,
        pane,
        options,
        appliedOptions: [],
        data: [],
        markers: [],
        priceLines: [],
        removedPriceLines: 0,
        primitives: [],
        detachedPrimitives: 0,
      };
      drawn.series.push(record);
      return {
        record,
        setData(data: unknown[]) {
          record.data = data;
        },
        update(point: unknown) {
          record.data = [...record.data, point];
        },
        attachPrimitive(primitive: unknown) {
          record.primitives.push(primitive);
        },
        detachPrimitive(primitive: unknown) {
          record.detachedPrimitives += 1;
          record.primitives = record.primitives.filter((p) => p !== primitive);
        },
        applyOptions(opts: unknown) {
          record.appliedOptions.push(opts);
        },
        createPriceLine(line: { price: number; title?: string }) {
          record.priceLines.push(line);
          return line;
        },
        removePriceLine(line: { price: number; title?: string }) {
          record.removedPriceLines += 1;
          record.priceLines = record.priceLines.filter((l) => l !== line);
        },
      };
    },
    priceScale() {
      return { applyOptions() {} };
    },
    removeSeries() {
      drawn.removedSeries += 1;
    },
    subscribeCrosshairMove(fn: (param: unknown) => void) {
      drawn.crosshairListeners.push(fn);
    },
    unsubscribeCrosshairMove(fn: (param: unknown) => void) {
      drawn.crosshairListeners = drawn.crosshairListeners.filter((l) => l !== fn);
    },
    timeScale: () => ({ fitContent() {} }),
    applyOptions() {},
    remove() {
      drawn.removedCharts += 1;
    },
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
