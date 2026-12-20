import { ColorType, type DeepPartial, type ChartOptions } from "lightweight-charts";

function cssVar(name: string, fallback: string): string {
  const value = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  return value === "" ? fallback : value;
}

export function chartColors() {
  return {
    text: cssVar("--text", "#222"),
    grid: cssVar("--border", "#ddd"),
    up: cssVar("--gain", "#15803d"),
    down: cssVar("--loss", "#b91c1c"),
    accent: cssVar("--accent", "#2563eb"),
  };
}

export function chartOptions(): DeepPartial<ChartOptions> {
  const c = chartColors();
  return {
    autoSize: true,
    layout: {
      background: { type: ColorType.Solid, color: "transparent" },
      textColor: c.text,
    },
    grid: { vertLines: { color: c.grid }, horzLines: { color: c.grid } },
    timeScale: { timeVisible: true, secondsVisible: false },
  };
}

/** Call `onChange` when the OS switches between light and dark. Returns the unsubscribe. */
export function onThemeChange(onChange: () => void): () => void {
  if (typeof window.matchMedia !== "function") return () => undefined;
  const query = window.matchMedia("(prefers-color-scheme: dark)");
  query.addEventListener("change", onChange);
  return () => {
    query.removeEventListener("change", onChange);
  };
}
