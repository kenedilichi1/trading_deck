

export interface ChartEvent {
  /** When it happened (calendar time or publication time). */
  time: string;
  /** The bar it sits on. */
  barTime: string;
  severity: "severe" | "elevated";
  currency: string;
  title: string;
  kind: "calendar" | "news";
}

/** Forex sessions by UTC hour. They overlap in real life; the London and New York overlap is
 * shown as its own band because it is usually the busiest time. */
export type SessionName = "asia" | "london" | "overlap" | "newyork" | "quiet";

export interface SessionRun {
  from: string;
  to: string;
  color: string;
}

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
