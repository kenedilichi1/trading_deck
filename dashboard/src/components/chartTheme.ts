import { ColorType, type DeepPartial, type ChartOptions } from "lightweight-charts";

function cssVar(name: string, fallback: string): string {
  const value = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  return value === "" ? fallback : value;
}

function isDark(): boolean {
  return document.documentElement.getAttribute("data-mantine-color-scheme") === "dark";
}

/** Colours for the chart, from the desk's semantic tokens (styles.css), so it follows the
 * dark or light scheme the owner picked. */
export function chartColors() {
  const dark = isDark();
  return {
    text: dark ? "#aeb8c6" : "#495057",
    grid: dark ? "rgba(143, 155, 173, 0.10)" : "rgba(92, 101, 119, 0.14)",
    up: cssVar("--desk-gain", "#15803d"),
    down: cssVar("--desk-loss", "#b91c1c"),
    accent: cssVar("--mantine-color-indigo-5", "#2563eb"),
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
    rightPriceScale: { borderColor: c.grid },
    timeScale: { timeVisible: true, secondsVisible: false, borderColor: c.grid },
  };
}

/** Call `onChange` when the owner switches between dark and light. Returns the unsubscribe. */
export function onThemeChange(onChange: () => void): () => void {
  if (typeof MutationObserver !== "function") return () => undefined;
  const observer = new MutationObserver(onChange);
  observer.observe(document.documentElement, {
    attributes: true,
    attributeFilter: ["data-mantine-color-scheme"],
  });
  return () => {
    observer.disconnect();
  };
}
