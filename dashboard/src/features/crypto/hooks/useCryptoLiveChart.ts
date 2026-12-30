import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "@/api/client";
import { applyTickToBars, mergeBars } from "@/features/charts/utils/chartBars";
import type {
  CryptoBarsResponse,
  CryptoBarsSource,
  CryptoFetchTimeframe,
} from "@/types/crypto";

export type CryptoStreamState = "connecting" | "live" | "error";

export interface CryptoLiveQuote {
  last: string;
  bid: string | null;
  ask: string | null;
  dir: "up" | "down" | "flat";
}

export interface UseCryptoLiveChartOptions {
  symbol: string;
  timeframe: CryptoFetchTimeframe;
  mode: CryptoBarsSource;
  refreshKey: number;
}

type FetchRecord =
  | {
      key: string;
      status: "ready";
      data: CryptoBarsResponse;
      bars: CryptoBarsResponse["bars"];
    }
  | {
      key: string;
      status: "error";
      message: string;
    };

interface StreamRecord {
  key: string;
  state: CryptoStreamState;
  error: string | null;
  quote: CryptoLiveQuote | null;
}

const RESYNC_INTERVAL_MS = 30_000;
const BARS_LIMIT = 500;
const EMPTY_BARS: CryptoBarsResponse["bars"] = [];

function nextCryptoQuote(
  prev: CryptoLiveQuote | null,
  tick: { last: string; bid: string | null; ask: string | null },
): CryptoLiveQuote {
  const prevPx = Number(prev?.last ?? "NaN");
  const curPx = Number(tick.last);
  let dir: CryptoLiveQuote["dir"] = "flat";
  if (Number.isFinite(prevPx) && Number.isFinite(curPx)) {
    if (curPx > prevPx) dir = "up";
    else if (curPx < prevPx) dir = "down";
    else dir = prev?.dir ?? "flat";
  }
  return {
    last: tick.last,
    bid: tick.bid,
    ask: tick.ask,
    dir,
  };
}

/** Loads Gate.io crypto candles, subscribes to real-time SSE ticks in live mode,
 * and gently resyncs authoritative candles every 30s without disrupting chart zoom. */
export function useCryptoLiveChart({
  symbol,
  timeframe,
  mode,
  refreshKey,
}: UseCryptoLiveChartOptions) {
  const [reloadTick, setReloadTick] = useState(0);
  const [record, setRecord] = useState<FetchRecord | null>(null);
  const [streamRecord, setStreamRecord] = useState<StreamRecord | null>(null);

  const effectiveRefreshKey = mode === "stored" ? refreshKey : 0;
  const requestKey = `${symbol}:${timeframe}:${mode}:${effectiveRefreshKey}:${reloadTick}`;
  const streamKey = `${mode}:${symbol}`;

  const timeframeRef = useRef<CryptoFetchTimeframe>(timeframe);
  const requestKeyRef = useRef<string>(requestKey);

  const data =
    record?.key === requestKey && record.status === "ready"
      ? record.data
      : null;

  useEffect(() => {
    timeframeRef.current = timeframe;
    requestKeyRef.current = requestKey;
  }, [timeframe, requestKey]);

  // Initial and manual bar fetch, with stale-response cancellation.
  useEffect(() => {
    let active = true;
    api
      .cryptoBars(symbol, timeframe, BARS_LIMIT, mode)
      .then((res) => {
        if (!active) return;
        setRecord({
          key: requestKey,
          status: "ready",
          data: res,
          bars: res.bars,
        });
      })
      .catch((err: unknown) => {
        if (!active) return;
        const message = err instanceof Error ? err.message : String(err);
        setRecord({
          key: requestKey,
          status: "error",
          message,
        });
      });
    return () => {
      active = false;
    };
  }, [symbol, timeframe, mode, requestKey]);

  // Real-time Gate.io SSE tick stream in live mode.
  useEffect(() => {
    if (mode !== "live" || typeof EventSource !== "function") return;

    let closed = false;
    const es = new EventSource(
      `/api/crypto/stream?symbol=${encodeURIComponent(symbol)}`,
    );

    es.addEventListener("status", (ev) => {
      if (closed) return;
      try {
        const msg = JSON.parse((ev as MessageEvent<string>).data) as {
          state?: string;
          error?: string;
        };
        if (msg.state === "connected") {
          setStreamRecord((prev) => ({
            key: streamKey,
            state: "live",
            error: null,
            quote: prev?.key === streamKey ? prev.quote : null,
          }));
        } else if (
          msg.state === "retrying" ||
          msg.state === "error" ||
          msg.error
        ) {
          setStreamRecord((prev) => ({
            key: streamKey,
            state: "error",
            error: msg.error ?? "Gate.io stream retrying",
            quote: prev?.key === streamKey ? prev.quote : null,
          }));
        }
      } catch {
        // Ignore malformed status frames.
      }
    });

    es.addEventListener("tick", (ev) => {
      if (closed) return;
      try {
        const tick = JSON.parse((ev as MessageEvent<string>).data) as {
          time: string;
          last?: string;
          bid?: string | null;
          ask?: string | null;
        };
        const px = tick.last ?? tick.bid ?? tick.ask;
        setStreamRecord((prev) => {
          const prevQuote = prev?.key === streamKey ? prev.quote : null;
          return {
            key: streamKey,
            state: "live",
            error: null,
            quote: px
              ? nextCryptoQuote(prevQuote, {
                  last: px,
                  bid: tick.bid ?? null,
                  ask: tick.ask ?? null,
                })
              : prevQuote,
          };
        });
        if (px) {
          setRecord((prev) => {
            if (
              !prev ||
              prev.key !== requestKeyRef.current ||
              prev.status !== "ready" ||
              prev.data.source !== "live" ||
              prev.bars.length === 0
            ) {
              return prev;
            }
            const nextBars = applyTickToBars(
              prev.bars,
              tick.time,
              px,
              timeframeRef.current,
              prev.data.digits,
            );
            if (nextBars === prev.bars) return prev;
            return {
              ...prev,
              bars: nextBars,
            };
          });
        }
      } catch {
        // Ignore malformed tick frames.
      }
    });

    es.onerror = () => {
      if (closed) return;
      setStreamRecord((prev) => ({
        key: streamKey,
        state: "error",
        error: prev?.key === streamKey ? prev.error : null,
        quote: prev?.key === streamKey ? prev.quote : null,
      }));
    };

    return () => {
      closed = true;
      es.close();
    };
  }, [mode, symbol, streamKey]);

  // Gentle 30-second bar resync in live mode to reconcile completed candles and fallback transitions.
  useEffect(() => {
    if (mode !== "live") return;
    let active = true;
    const id = window.setInterval(() => {
      api
        .cryptoBars(symbol, timeframe, BARS_LIMIT, "live")
        .then((res) => {
          if (!active) return;
          setRecord((prev) => {
            if (!prev || prev.key !== requestKey || prev.status !== "ready") {
              return {
                key: requestKey,
                status: "ready",
                data: res,
                bars: res.bars,
              };
            }
            if (res.source === "live" && prev.data.source === "live") {
              const merged = mergeBars(prev.bars, res.bars);
              return {
                key: requestKey,
                status: "ready",
                data: {
                  ...res,
                  count: merged.length,
                },
                bars: merged,
              };
            }
            return {
              key: requestKey,
              status: "ready",
              data: res,
              bars: res.bars,
            };
          });
        })
        .catch(() => {
          // Keep existing candles on screen across transient resync failures.
        });
    }, RESYNC_INTERVAL_MS);

    return () => {
      active = false;
      window.clearInterval(id);
    };
  }, [mode, symbol, timeframe, requestKey]);

  const reload = useCallback(() => {
    setReloadTick((n) => n + 1);
  }, []);

  const loading = record?.key !== requestKey;
  const error =
    record?.key === requestKey && record.status === "error"
      ? record.message
      : null;
  const bars =
    record?.key === requestKey && record.status === "ready"
      ? record.bars
      : EMPTY_BARS;

  const streamState: CryptoStreamState =
    streamRecord?.key === streamKey ? streamRecord.state : "connecting";
  const streamError: string | null =
    streamRecord?.key === streamKey ? streamRecord.error : null;
  const quote: CryptoLiveQuote | null =
    streamRecord?.key === streamKey ? streamRecord.quote : null;

  return {
    loading,
    error,
    data,
    bars,
    streamState,
    streamError,
    quote,
    reload,
  };
}
