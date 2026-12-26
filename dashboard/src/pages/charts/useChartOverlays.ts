import { useMemo } from "react";
import { useOutletContext } from "react-router-dom";
import { api } from "@/api/client";
import type { ChartLine, ChartMarker } from "@/components/CandleChart";
import type { ShellContext } from "@/components/Shell";
import { chartEvents, eventMarkers } from "@/lib/chartEvents";
import { useApi } from "@/lib/useApi";

/** The news events behind the "!!" marks, and the open trades behind the Entry/Stop lines. */
export function useChartOverlays(
  symbol: string,
  bars: { time: string }[],
  timeframe: string,
  showEvents: boolean,
) {
  const calendarApi = useApi(
    () => api.intelligenceCalendar({ days_back: 30, days_ahead: 7 }),
    "charts-calendar",
  );
  const newsApi = useApi(
    () => api.intelligenceNews({ limit: 300 }),
    "charts-news",
  );
  const shell = useOutletContext<ShellContext | undefined>();

  const events = useMemo(() => {
    if (!showEvents) return [];
    return chartEvents(
      {
        calendar:
          calendarApi.state.status === "ready"
            ? calendarApi.state.data.events
            : [],
        news: newsApi.state.status === "ready" ? newsApi.state.data.items : [],
      },
      symbol,
      bars,
      timeframe,
    );
  }, [showEvents, calendarApi.state, newsApi.state, symbol, bars, timeframe]);

  const markers: ChartMarker[] = useMemo(
    () =>
      showEvents
        ? eventMarkers(
            {
              calendar:
                calendarApi.state.status === "ready"
                  ? calendarApi.state.data.events
                  : [],
              news:
                newsApi.state.status === "ready"
                  ? newsApi.state.data.items
                  : [],
            },
            symbol,
            bars,
            timeframe,
          )
        : [],
    [showEvents, calendarApi.state, newsApi.state, symbol, bars, timeframe],
  );

  const positions = shell?.overview?.open_positions;
  const lines: ChartLine[] = useMemo(
    () =>
      (positions ?? [])
        .filter((p) => p.symbol === symbol)
        .flatMap((p) => [
          { price: p.entry_price, title: "Entry", color: "#8f9bad" },
          { price: p.stop_price, title: "Stop-loss", color: "#ff6b6b" },
          ...(p.take_profit_price
            ? [
                {
                  price: p.take_profit_price,
                  title: "Target",
                  color: "#3ddbb0",
                },
              ]
            : []),
        ]),
    [positions, symbol],
  );

  return { events, markers, lines };
}
