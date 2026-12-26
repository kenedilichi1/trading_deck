import { useEffect, useState } from "react";
import { SPEED_MS } from "@/features/charts/utils/chartOptions";
import { startIndexFor } from "@/features/charts/utils/chartBars";

/** Play, step, reset and scrub through the stored bars of the chart. */
export function useReplay(totalBars: number) {
  const [playing, setPlaying] = useState(false);
  const [speed, setSpeed] = useState("2");
  const [cursor, setCursor] = useState<number | null>(null);

  useEffect(() => {
    if (!playing || totalBars === 0) return;
    const ms = SPEED_MS[speed] ?? 300;
    const timer = window.setInterval(() => {
      setCursor((prev) => {
        const current = prev ?? startIndexFor(totalBars);
        if (current >= totalBars) {
          setPlaying(false);
          return totalBars;
        }
        return current + 1;
      });
    }, ms);
    return () => {
      window.clearInterval(timer);
    };
  }, [playing, speed, totalBars]);

  const effectiveCount =
    cursor === null ? totalBars : Math.max(1, Math.min(cursor, totalBars));

  return {
    playing,
    speed,
    setSpeed,
    cursor,
    effectiveCount,
    resetPlayback: () => {
      setPlaying(false);
      setCursor(null);
    },
    togglePlay: () => {
      if (totalBars === 0) return;
      if (playing) {
        setPlaying(false);
        return;
      }
      if (cursor === null || cursor >= totalBars)
        setCursor(startIndexFor(totalBars));
      setPlaying(true);
    },
    step: () => {
      if (totalBars === 0) return;
      setPlaying(false);
      setCursor((prev) =>
        Math.min(totalBars, (prev ?? startIndexFor(totalBars)) + 1),
      );
    },
    reset: () => {
      if (totalBars === 0) return;
      setPlaying(false);
      setCursor(startIndexFor(totalBars));
    },
    showAll: () => {
      setPlaying(false);
      setCursor(null);
    },
    seek: (v: number) => {
      setPlaying(false);
      setCursor(v);
    },
  };
}
