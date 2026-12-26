import type { BarsView } from "@/types/api";

export interface ChartBarsQuery {
  symbol?: string;
  timeframe?: "M15" | "H1" | "H4" | "D1";
  limit?: number;
  strategy?: string;
}

export interface ChartOverlayPoint {
  time: string;
  value: number;
}

export interface ChartOverlaySeries {
  id: string;
  label: string;
  color: string;
  line_style: "solid" | "dashed" | "dotted";
  line_width: 1 | 2 | 3 | 4;
  points: ChartOverlayPoint[];
}

export interface ChartStrategyOption {
  name: string;
  group: string;
  timeframe: string;
  source: string;
  summary: string;
}

export interface ChartMarkerItem {
  time: string;
  position: "aboveBar" | "belowBar";
  shape: "arrowUp" | "arrowDown" | "circle";
  color: string;
  text: string;
}

export type LiveTimeframe = "M1" | "M5" | "M15" | "H1" | "H4" | "D1" | "W1" | "MN1";

export interface LiveChartView {
  symbol: string;
  timeframe: LiveTimeframe;
  precision: number;
  source: string;
  strategy?: string | null;
  bars: BarsView["bars"];
  overlays?: ChartOverlaySeries[];
  oldest_time: string | null;
  newest_time: string | null;
  available_pairs: string[];
  available_strategies?: ChartStrategyOption[];
  warnings: string[];
}

export interface ChartBarsView {
  symbol: string;
  timeframe: "M15" | "H1" | "H4" | "D1";
  precision: number;
  strategy: string | null;
  bars: BarsView["bars"];
  overlays: ChartOverlaySeries[];
  markers?: ChartMarkerItem[];
  available_pairs: string[];
  available_strategies: ChartStrategyOption[];
  warnings: string[];
}
