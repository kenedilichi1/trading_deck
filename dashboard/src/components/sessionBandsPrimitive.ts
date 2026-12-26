import type { IChartApi, ISeriesPrimitive, SeriesAttachedParameter, UTCTimestamp } from "lightweight-charts";
import type { SessionRun } from "@/lib/sessions";

interface BitmapScope {
  context: CanvasRenderingContext2D;
  bitmapSize: { width: number; height: number };
  horizontalPixelRatio: number;
}
interface Target {
  useBitmapCoordinateSpace: (draw: (scope: BitmapScope) => void) => void;
}

const seconds = (iso: string) => (Date.parse(iso) / 1000) as UTCTimestamp;

/** Paints each trading session as one continuous, full-height band behind the candles. A series
 * primitive, so the band is exactly as wide as the bars it covers (no gaps between them). */
export class SessionBandsPrimitive implements ISeriesPrimitive {
  private chart: IChartApi | null = null;
  private requestUpdate: (() => void) | null = null;
  private runs: SessionRun[] = [];

  setRuns(runs: SessionRun[]): void {
    this.runs = runs;
    this.requestUpdate?.();
  }

  attached(param: SeriesAttachedParameter): void {
    this.chart = param.chart;
    this.requestUpdate = param.requestUpdate;
  }

  detached(): void {
    this.chart = null;
    this.requestUpdate = null;
  }

  paneViews() {
    return [
      {
        zOrder: () => "bottom" as const,
        renderer: () => ({
          draw: (target: Target) => {
            const chart = this.chart;
            if (!chart || this.runs.length === 0) return;
            const scale = chart.timeScale();
            const half = scale.options().barSpacing / 2;
            target.useBitmapCoordinateSpace(({ context, bitmapSize, horizontalPixelRatio }) => {
              for (const run of this.runs) {
                const x0 = scale.timeToCoordinate(seconds(run.from));
                const x1 = scale.timeToCoordinate(seconds(run.to));
                if (x0 === null || x1 === null) continue;
                const left = Math.round((x0 - half) * horizontalPixelRatio);
                const right = Math.round((x1 + half) * horizontalPixelRatio);
                context.fillStyle = run.color;
                context.fillRect(left, 0, right - left, bitmapSize.height);
              }
            });
          },
        }),
      },
    ];
  }
}
