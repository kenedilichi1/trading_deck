import { useCallback, useEffect, useRef, useState } from "react";
import { api, type LiveChartView, type LiveTimeframe } from "@/api/client";
import type { BarsView } from "@/api/types";
import { applyTickToBars, mergeBars } from "./helpers";

export type StreamState = "connecting" | "live" | "error";
export interface LiveQuote {
  bid: string | null;
  ask: string | null;
  dir: "up" | "down" | "flat";
}

interface Options {
  enabled: boolean;
  symbol: string;
  timeframe: LiveTimeframe;
  strategy: string;
  indicators: string[];
  autoRefresh: boolean;
}

function requestFor({
  symbol,
  timeframe,
  strategy,
  indicators,
}: Pick<Options, "symbol" | "timeframe" | "strategy" | "indicators">) {
  return {
    symbol,
    timeframe,
    count: 600,
    ...(strategy ? { strategy } : {}),
    ...(indicators.length > 0 ? { indicators: indicators.join(",") } : {}),
  };
}

function nextQuote(
  prev: LiveQuote | null,
  tick: { bid: string | null; ask: string | null },
): LiveQuote {
  const prevPx = Number(prev?.bid ?? prev?.ask ?? "NaN");
  const curPx = Number(tick.bid ?? tick.ask ?? "NaN");
  let dir: LiveQuote["dir"] = "flat";
  if (Number.isFinite(prevPx) && Number.isFinite(curPx)) {
    if (curPx > prevPx) dir = "up";
    else if (curPx < prevPx) dir = "down";
    else dir = prev?.dir ?? "flat";
  }
  return { bid: tick.bid, ask: tick.ask, dir };
}

/** Bars, quote and stream state of the live (broker) chart: loads the bars, walks back in time,
 * and applies each tick of the price stream to the forming candle. */
export function useLiveChart(options: Options) {
  const { enabled, symbol, timeframe, autoRefresh } = options;
  const [view, setView] = useState<LiveChartView | null>(null);
  const [bars, setBars] = useState<BarsView["bars"]>([]);
  const [loading, setLoading] = useState(false);
  const [loadingOlder, setLoadingOlder] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [quote, setQuote] = useState<LiveQuote | null>(null);
  const [streamState, setStreamState] = useState<StreamState>("connecting");
  const precisionRef = useRef(5);
  useEffect(() => {
    precisionRef.current = view?.precision ?? 5;
  }, [view?.precision]);

  const { strategy, indicators } = options;
  const fetchLatest = useCallback(
    async (replace: boolean) => {
      if (replace) setLoading(true);
      setError(null);
      try {
        const res = await api.liveChartBars(
          requestFor({ symbol, timeframe, strategy, indicators }),
        );
        setView(res);
        setBars((prev) => (replace ? res.bars : mergeBars(prev, res.bars)));
      } catch (e) {
        setError(e instanceof Error ? e.message : String(e));
      } finally {
        if (replace) setLoading(false);
      }
    },
    [symbol, timeframe, strategy, indicators],
  );

  const loadOlder = async () => {
    const oldest = bars[0]?.time;
    if (!oldest) return;
    setLoadingOlder(true);
    setError(null);
    try {
      const before = new Date(Date.parse(oldest) - 1000).toISOString();
      const res = await api.liveChartBars({
        ...requestFor({ symbol, timeframe, strategy, indicators }),
        before,
      });
      if (res.warnings.length > 0) {
        setView((prev) => (prev ? { ...prev, warnings: res.warnings } : res));
      }
      setBars((prev) => mergeBars(res.bars, prev));
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setLoadingOlder(false);
    }
  };

  // Load bars when entering live mode or changing pair/timeframe.
  useEffect(() => {
    if (!enabled) return;
    const id = window.setTimeout(() => {
      void fetchLatest(true);
    }, 0);
    return () => {
      window.clearTimeout(id);
    };
  }, [enabled, fetchLatest]);

  // The price stream updates the forming candle on every tick.
  useEffect(() => {
    if (!enabled || !autoRefresh || typeof EventSource !== "function") return;
    const es = new EventSource(
      `/api/charts/stream?symbol=${encodeURIComponent(symbol)}`,
    );
    es.addEventListener("status", (ev) => {
      try {
        const msg = JSON.parse((ev as MessageEvent<string>).data) as {
          state?: string;
          error?: string;
        };
        if (msg.state === "connected") {
          setStreamState("live");
        } else if (msg.error) {
          setStreamState("error");
          setError(msg.error);
        }
      } catch {
        // Ignore malformed status frames.
      }
    });
    es.addEventListener("tick", (ev) => {
      try {
        const tick = JSON.parse((ev as MessageEvent<string>).data) as {
          time: string;
          bid: string | null;
          ask: string | null;
        };
        const px = tick.bid ?? tick.ask;
        setStreamState("live");
        setQuote((prev) => nextQuote(prev, tick));
        if (px) {
          setBars((prev) =>
            applyTickToBars(
              prev,
              tick.time,
              px,
              timeframe,
              precisionRef.current,
            ),
          );
        }
      } catch {
        // Ignore malformed tick frames.
      }
    });
    es.onerror = () => {
      setStreamState("error");
    };
    return () => {
      es.close();
    };
  }, [enabled, autoRefresh, symbol, timeframe]);

  return {
    view,
    bars,
    loading,
    loadingOlder,
    error,
    quote,
    streamState,
    refresh: () => fetchLatest(false),
    loadOlder,
    clearQuote: () => {
      setQuote(null);
    },
  };
}
