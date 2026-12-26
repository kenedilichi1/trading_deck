import {
  Alert,
  Badge,
  Button,
  Card,
  Group,
  MultiSelect,
  SegmentedControl,
  Select,
  Slider,
  Stack,
  Switch,
  Text,
  Title,
} from "@mantine/core";
import {
  IconArrowLeft,
  IconPlayerPause,
  IconPlayerPlay,
  IconPlayerSkipForward,
  IconRefresh,
  IconRotateClockwise,
} from "@tabler/icons-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  useNavigate,
  useOutletContext,
  useSearchParams,
} from "react-router-dom";
import {
  api,
  type ChartBarsQuery,
  type LiveChartView,
  type LiveTimeframe,
} from "../api/client";
import type { BarsView } from "../api/types";
import {
  CandleChart,
  type ChartLine,
  type ChartMarker,
  type ChartOverlay,
} from "../components/CandleChart";
import { ErrorNote, Loading } from "../components/States";
import { describeFreshness, describeStoredHistory } from "../lib/freshness";
import { FreshnessChip } from "../components/ui/Chips";
import { Price } from "../components/ui/Numbers";
import type { ShellContext } from "../components/Shell";
import { eventMarkers } from "../lib/chartEvents";
import { pairLabel } from "../lib/plainEnglish";
import { SESSION_COLOR, SESSION_LABEL, sessionBands } from "../lib/sessions";
import { useApi } from "../lib/useApi";

const STORED_TIMEFRAMES: {
  label: string;
  value: NonNullable<ChartBarsQuery["timeframe"]>;
}[] = [
  { label: "M15", value: "M15" },
  { label: "H1", value: "H1" },
  { label: "H4", value: "H4" },
  { label: "D1", value: "D1" },
];

const LIVE_TIMEFRAMES: { label: string; value: LiveTimeframe }[] = [
  { label: "M1", value: "M1" },
  { label: "M5", value: "M5" },
  { label: "M15", value: "M15" },
  { label: "H1", value: "H1" },
  { label: "H4", value: "H4" },
  { label: "D1", value: "D1" },
  { label: "W1", value: "W1" },
  { label: "MN1", value: "MN1" },
];

const INDICATOR_OPTIONS = [
  { label: "EMA 20", value: "ema_20" },
  { label: "EMA 50", value: "ema_50" },
  { label: "EMA 200", value: "ema_200" },
  { label: "SMA 200", value: "sma_200" },
  { label: "Bollinger (20, 2)", value: "bollinger" },
  { label: "Donchian (20)", value: "donchian_20" },
];

const LIMIT_OPTIONS = [
  { label: "150 bars", value: "150" },
  { label: "300 bars", value: "300" },
  { label: "500 bars", value: "500" },
  { label: "1000 bars", value: "1000" },
];

const SPEED_MS: Record<string, number> = {
  "1": 600,
  "2": 300,
  "5": 120,
  "10": 60,
};

const SPEED_OPTIONS = [
  { label: "1×", value: "1" },
  { label: "2×", value: "2" },
  { label: "5×", value: "5" },
  { label: "10×", value: "10" },
];

function startIndexFor(total: number): number {
  if (total <= 2) return total;
  return Math.max(1, Math.min(50, Math.floor(total / 3)));
}

function formatBarTime(iso: string): string {
  return iso.replace("T", " ").replace("Z", " UTC");
}

function mergeBars(
  existing: BarsView["bars"],
  incoming: BarsView["bars"],
): BarsView["bars"] {
  const byTime = new Map<string, BarsView["bars"][number]>();
  for (const bar of existing) byTime.set(bar.time, bar);
  for (const bar of incoming) byTime.set(bar.time, bar);
  return [...byTime.values()].sort((a, b) => a.time.localeCompare(b.time));
}

function bucketStartIso(tickIso: string, tf: LiveTimeframe): string {
  const ms = Date.parse(tickIso);
  const d = new Date(ms);
  if (tf === "MN1") {
    return new Date(Date.UTC(d.getUTCFullYear(), d.getUTCMonth(), 1))
      .toISOString()
      .replace(".000Z", "Z");
  }
  if (tf === "W1") {
    const day = d.getUTCDay();
    const diff = day === 0 ? 6 : day - 1;
    return new Date(
      Date.UTC(d.getUTCFullYear(), d.getUTCMonth(), d.getUTCDate() - diff),
    )
      .toISOString()
      .replace(".000Z", "Z");
  }
  const periodMs: Record<Exclude<LiveTimeframe, "W1" | "MN1">, number> = {
    M1: 60_000,
    M5: 300_000,
    M15: 900_000,
    H1: 3_600_000,
    H4: 14_400_000,
    D1: 86_400_000,
  };
  const step = periodMs[tf];
  return new Date(Math.floor(ms / step) * step)
    .toISOString()
    .replace(".000Z", "Z");
}

function applyTickToBars(
  bars: BarsView["bars"],
  tickIso: string,
  priceStr: string,
  tf: LiveTimeframe,
  precision: number,
): BarsView["bars"] {
  const bucket = bucketStartIso(tickIso, tf);
  const px = Number(priceStr);
  if (!Number.isFinite(px)) return bars;
  const formatted = px.toFixed(precision);
  const last = bars.at(-1);
  if (!last || last.time < bucket) {
    return [
      ...bars,
      {
        time: bucket,
        open: formatted,
        high: formatted,
        low: formatted,
        close: formatted,
        volume: 1,
      },
    ];
  }
  if (last.time !== bucket) return bars;
  const nextHigh = Math.max(Number(last.high), px).toFixed(precision);
  const nextLow = Math.min(Number(last.low), px).toFixed(precision);
  return [
    ...bars.slice(0, -1),
    {
      ...last,
      high: nextHigh,
      low: nextLow,
      close: formatted,
      volume: last.volume + 1,
    },
  ];
}

export function ChartsPage({
  defaultMode = "live",
}: { defaultMode?: "stored" | "live" } = {}) {
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const initialSymbol =
    searchParams.get("symbol")?.trim().toUpperCase() || "EURUSD";
  const initialStrategy = searchParams.get("strategy")?.trim() || "";
  const rawTf = searchParams.get("timeframe")?.trim().toUpperCase() || "";
  const validStoredTf = STORED_TIMEFRAMES.some((t) => t.value === rawTf)
    ? (rawTf as NonNullable<ChartBarsQuery["timeframe"]>)
    : "H1";
  const validLiveTf = LIVE_TIMEFRAMES.some((t) => t.value === rawTf)
    ? (rawTf as LiveTimeframe)
    : "M15";

  const [mode, setMode] = useState<"stored" | "live">(defaultMode);
  const [symbol, setSymbol] = useState(initialSymbol);
  const [timeframe, setTimeframe] =
    useState<NonNullable<ChartBarsQuery["timeframe"]>>(validStoredTf);
  const [liveTimeframe, setLiveTimeframe] =
    useState<LiveTimeframe>(validLiveTf);
  const [limit, setLimit] = useState("300");
  const [strategy, setStrategy] = useState<string>(initialStrategy);
  const [indicators, setIndicators] = useState<string[]>([]);
  const [showSignals, setShowSignals] = useState(true);
  const [showSessions, setShowSessions] = useState(true);
  const [showEvents, setShowEvents] = useState(true);

  // Replay playback state (stored mode only)
  const [playing, setPlaying] = useState(false);
  const [speed, setSpeed] = useState("2");
  const [cursor, setCursor] = useState<number | null>(null);

  // Live mode state
  const [liveView, setLiveView] = useState<LiveChartView | null>(null);
  const [liveBars, setLiveBars] = useState<BarsView["bars"]>([]);
  const [liveLoading, setLiveLoading] = useState(false);
  const [liveLoadingOlder, setLiveLoadingOlder] = useState(false);
  const [liveError, setLiveError] = useState<string | null>(null);
  const [liveAutoRefresh, setLiveAutoRefresh] = useState(true);
  const [nowMs, setNowMs] = useState(() => Date.now());
  useEffect(() => {
    const timer = setInterval(() => {
      setNowMs(Date.now());
    }, 60_000);
    return () => {
      clearInterval(timer);
    };
  }, []);
  const [liveQuote, setLiveQuote] = useState<{
    bid: string | null;
    ask: string | null;
    dir: "up" | "down" | "flat";
  } | null>(null);
  const [streamState, setStreamState] = useState<
    "connecting" | "live" | "error"
  >("connecting");
  const livePrecisionRef = useRef<number>(5);
  useEffect(() => {
    livePrecisionRef.current = liveView?.precision ?? 5;
  }, [liveView?.precision]);

  const queryKey = `charts:${symbol}:${timeframe}:${limit}:${strategy}`;
  const chartApi = useApi(
    () =>
      mode === "stored"
        ? api.chartBars({
            symbol,
            timeframe,
            limit: Number(limit),
            ...(strategy ? { strategy } : {}),
          })
        : Promise.resolve(null),
    mode === "stored" ? queryKey : "charts:live-paused",
  );

  const fetchLiveLatest = useCallback(
    async (replace: boolean) => {
      if (replace) setLiveLoading(true);
      setLiveError(null);
      try {
        const res = await api.liveChartBars({
          symbol,
          timeframe: liveTimeframe,
          count: 600,
          ...(strategy ? { strategy } : {}),
          ...(indicators.length > 0
            ? { indicators: indicators.join(",") }
            : {}),
        });
        setLiveView(res);
        setLiveBars((prev) => (replace ? res.bars : mergeBars(prev, res.bars)));
      } catch (e) {
        setLiveError(e instanceof Error ? e.message : String(e));
      } finally {
        if (replace) setLiveLoading(false);
      }
    },
    [symbol, liveTimeframe, strategy, indicators],
  );

  const handleLoadOlder = async () => {
    const oldest = liveBars[0]?.time;
    if (!oldest) return;
    setLiveLoadingOlder(true);
    setLiveError(null);
    try {
      const before = new Date(Date.parse(oldest) - 1000).toISOString();
      const res = await api.liveChartBars({
        symbol,
        timeframe: liveTimeframe,
        count: 600,
        before,
        ...(strategy ? { strategy } : {}),
        ...(indicators.length > 0 ? { indicators: indicators.join(",") } : {}),
      });
      if (res.warnings.length > 0) {
        setLiveView((prev) =>
          prev ? { ...prev, warnings: res.warnings } : res,
        );
      }
      setLiveBars((prev) => mergeBars(res.bars, prev));
    } catch (e) {
      setLiveError(e instanceof Error ? e.message : String(e));
    } finally {
      setLiveLoadingOlder(false);
    }
  };

  // Load live bars when entering live mode or changing pair/timeframe.
  useEffect(() => {
    if (mode !== "live") return;
    const id = window.setTimeout(() => {
      void fetchLiveLatest(true);
    }, 0);
    return () => {
      window.clearTimeout(id);
    };
  }, [mode, fetchLiveLatest]);

  // Real-time SSE spot quote stream updates the forming candle immediately on every tick.
  useEffect(() => {
    if (
      mode !== "live" ||
      !liveAutoRefresh ||
      typeof EventSource !== "function"
    )
      return;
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
          setLiveError(msg.error);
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
        setLiveQuote((prev) => {
          const prevPx = Number(prev?.bid ?? prev?.ask ?? "NaN");
          const curPx = Number(px ?? "NaN");
          const dir =
            Number.isFinite(prevPx) && Number.isFinite(curPx)
              ? curPx > prevPx
                ? "up"
                : curPx < prevPx
                  ? "down"
                  : (prev?.dir ?? "flat")
              : "flat";
          return { bid: tick.bid, ask: tick.ask, dir };
        });
        if (px) {
          const precision = livePrecisionRef.current;
          setLiveBars((prev) =>
            applyTickToBars(prev, tick.time, px, liveTimeframe, precision),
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
  }, [mode, liveAutoRefresh, symbol, liveTimeframe]);

  const data = chartApi.state.status === "ready" ? chartApi.state.data : null;
  const totalBars = data?.bars.length ?? 0;

  // News and calendar events, shown as markers; open trades, shown as entry and stop lines.
  const calendarApi = useApi(
    () => api.intelligenceCalendar({ days_back: 30, days_ahead: 7 }),
    "charts-calendar",
  );
  const newsApi = useApi(
    () => api.intelligenceNews({ limit: 300 }),
    "charts-news",
  );
  const shell = useOutletContext<ShellContext | undefined>();

  const resetPlayback = () => {
    setPlaying(false);
    setCursor(null);
  };

  // Number keys pick a timeframe (1 = shortest). Ignored while typing or with a modifier held.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.metaKey || e.ctrlKey || e.altKey) return;
      const el = e.target;
      if (
        el instanceof HTMLElement &&
        (["INPUT", "TEXTAREA", "SELECT"].includes(el.tagName) ||
          el.isContentEditable)
      ) {
        return;
      }
      const index = Number(e.key) - 1;
      if (!Number.isInteger(index) || index < 0) return;
      if (mode === "live") {
        const next = LIVE_TIMEFRAMES[index];
        if (next) setLiveTimeframe(next.value);
      } else {
        const next = STORED_TIMEFRAMES[index];
        if (next) {
          resetPlayback();
          setTimeframe(next.value);
        }
      }
    };
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("keydown", onKey);
    };
  }, [mode]);

  // Advance playback cursor while playing.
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

  const visibleBars = useMemo(() => {
    if (!data) return [];
    return data.bars.slice(0, effectiveCount);
  }, [data, effectiveCount]);

  const cutoffTime = visibleBars.at(-1)?.time ?? null;

  const visibleOverlays: ChartOverlay[] = useMemo(() => {
    if (!data) return [];
    return data.overlays.map((o) => ({
      id: o.id,
      label: o.label,
      color: o.color,
      lineStyle: o.line_style,
      lineWidth: o.line_width,
      points:
        cursor === null || cutoffTime === null
          ? o.points
          : o.points.filter((pt) => pt.time <= cutoffTime),
    }));
  }, [data, cursor, cutoffTime]);

  const visibleMarkers: ChartMarker[] = useMemo(() => {
    if (!data || !showSignals) return [];
    const all = data.markers ?? [];
    if (cursor === null || cutoffTime === null) return all;
    return all.filter((m) => m.time <= cutoffTime);
  }, [data, showSignals, cursor, cutoffTime]);

  const shownBars = mode === "live" ? liveBars : visibleBars;
  const shownTimeframe = mode === "live" ? liveTimeframe : timeframe;
  const sessionData = useMemo(
    () => (showSessions ? sessionBands(shownBars, shownTimeframe) : []),
    [showSessions, shownBars, shownTimeframe],
  );
  const newsMarkers: ChartMarker[] = useMemo(() => {
    if (!showEvents) return [];
    return eventMarkers(
      {
        calendar:
          calendarApi.state.status === "ready"
            ? calendarApi.state.data.events
            : [],
        news: newsApi.state.status === "ready" ? newsApi.state.data.items : [],
      },
      symbol,
      shownBars,
      shownTimeframe,
    );
  }, [
    showEvents,
    calendarApi.state,
    newsApi.state,
    symbol,
    shownBars,
    shownTimeframe,
  ]);
  const allMarkers = useMemo(
    () => [...visibleMarkers, ...newsMarkers],
    [visibleMarkers, newsMarkers],
  );
  const tradeLines: ChartLine[] = useMemo(
    () =>
      (shell?.overview?.open_positions ?? [])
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
    [shell?.overview?.open_positions, symbol],
  );
  const freshness =
    mode === "live"
      ? describeFreshness(
          liveBars.at(-1)?.time ?? null,
          new Date(nowMs),
          liveTimeframe,
        )
      : describeStoredHistory(data?.bars.at(-1)?.time ?? null, new Date(nowMs));
  const lastClose =
    mode === "live"
      ? (liveBars.at(-1)?.close ?? null)
      : (data?.bars.at(-1)?.close ?? null);
  const headerPrice =
    mode === "live" ? (liveQuote?.bid ?? lastClose) : lastClose;
  const pricePrecision =
    mode === "live" ? (liveView?.precision ?? 5) : (data?.precision ?? 5);

  const pairOptions = (mode === "live"
    ? liveView?.available_pairs
    : data?.available_pairs
  )?.map((p) => ({ label: p, value: p })) ?? [
    { label: "EURUSD", value: "EURUSD" },
  ];

  const availableStrategies =
    mode === "live"
      ? (liveView?.available_strategies ?? [])
      : (data?.available_strategies ?? []);

  const strategyOptions = [
    { label: "Price only (no strategy)", value: "" },
    ...availableStrategies.map((s) => ({
      label: `${s.name} (${s.timeframe})`,
      value: s.name,
    })),
  ];

  const liveOverlays: ChartOverlay[] = useMemo(() => {
    return (liveView?.overlays ?? []).map((o) => ({
      id: o.id,
      label: o.label,
      color: o.color,
      lineStyle: o.line_style,
      lineWidth: o.line_width,
      points: o.points,
    }));
  }, [liveView?.overlays]);

  const selectedStrategy =
    availableStrategies.find((s) => s.name === strategy) ?? null;

  const handleStrategyChange = (value: string | null) => {
    resetPlayback();
    const next = value ?? "";
    setStrategy(next);
    const meta = data?.available_strategies.find((s) => s.name === next);
    if (
      meta &&
      (meta.timeframe === "M15" ||
        meta.timeframe === "H1" ||
        meta.timeframe === "H4" ||
        meta.timeframe === "D1")
    ) {
      setTimeframe(meta.timeframe);
    }
  };

  const handleTogglePlay = () => {
    if (totalBars === 0) return;
    if (playing) {
      setPlaying(false);
      return;
    }
    if (cursor === null || cursor >= totalBars) {
      setCursor(startIndexFor(totalBars));
    }
    setPlaying(true);
  };

  const handleStep = () => {
    if (totalBars === 0) return;
    setPlaying(false);
    setCursor((prev) => {
      const current = prev ?? startIndexFor(totalBars);
      return Math.min(totalBars, current + 1);
    });
  };

  const handleReset = () => {
    if (totalBars === 0) return;
    setPlaying(false);
    setCursor(startIndexFor(totalBars));
  };

  const handleShowAll = () => {
    setPlaying(false);
    setCursor(null);
  };

  return (
    <Stack gap="md">
      <Group justify="space-between" align="flex-end" wrap="wrap">
        <Stack gap={6}>
          <Group gap="sm" align="baseline" wrap="wrap">
            <Title order={1}>{pairLabel(symbol)}</Title>
            <Badge variant="light" color="gray" size="lg">
              {shownTimeframe}
            </Badge>
            {headerPrice !== null && (
              <Text fz={26} fw={700} component="span" aria-label="Latest price">
                <Price
                  value={headerPrice}
                  precision={pricePrecision}
                  symbol={symbol}
                />
              </Text>
            )}
            {mode === "live" && (
              <Badge
                color={
                  streamState === "live"
                    ? "teal"
                    : streamState === "error"
                      ? "red"
                      : "gray"
                }
                variant="light"
                size="sm"
              >
                {streamState === "live"
                  ? "Streaming from cTrader"
                  : streamState === "error"
                    ? "Stream retrying"
                    : "Connecting…"}
              </Badge>
            )}
          </Group>
          <FreshnessChip freshness={freshness} />
          <Text size="xs" c="dimmed">
            Keys 1 to {mode === "live" ? 8 : 4} switch timeframe. Press Ctrl+K
            to jump to another page.
          </Text>
        </Stack>
        <Group gap="xs">
          <SegmentedControl
            size="xs"
            data={[
              { label: "Live (cTrader)", value: "live" },
              { label: "Stored History", value: "stored" },
            ]}
            value={mode}
            onChange={(v) => {
              resetPlayback();
              setMode(v === "live" ? "live" : "stored");
            }}
            aria-label="Chart data source"
          />
          <Button
            variant="light"
            size="xs"
            leftSection={<IconRefresh size={14} />}
            onClick={() => {
              if (mode === "live") {
                void fetchLiveLatest(false);
              } else {
                chartApi.reload();
              }
            }}
          >
            Refresh
          </Button>
        </Group>
      </Group>

      <Card withBorder radius="md" p="md">
        <Group gap="md" align="flex-end" wrap="wrap">
          <Select
            label="Pair"
            data={pairOptions}
            value={symbol}
            onChange={(v) => {
              if (v) {
                resetPlayback();
                setLiveQuote(null);
                setSymbol(v);
              }
            }}
            w={130}
            aria-label="Pair"
          />

          {mode === "live" ? (
            <>
              <div>
                <Text size="sm" fw={500} mb={4}>
                  Timeframe
                </Text>
                <SegmentedControl
                  data={LIVE_TIMEFRAMES}
                  value={liveTimeframe}
                  onChange={(v) => {
                    setLiveTimeframe(v);
                  }}
                  aria-label="Live timeframe"
                />
              </div>
              <Select
                label="Strategy overlay"
                data={strategyOptions}
                value={strategy}
                onChange={(v) => {
                  setStrategy(v ?? "");
                }}
                w={230}
                aria-label="Live strategy overlay"
              />
              <MultiSelect
                label="Indicators"
                placeholder="EMA 20, SMA 200, ..."
                data={INDICATOR_OPTIONS}
                value={indicators}
                onChange={setIndicators}
                clearable
                w={260}
                aria-label="Standalone indicators"
              />
              <Button
                variant="default"
                size="xs"
                leftSection={<IconArrowLeft size={14} />}
                loading={liveLoadingOlder}
                disabled={liveBars.length === 0}
                onClick={() => {
                  void handleLoadOlder();
                }}
              >
                Load older
              </Button>
              <Switch
                label="Live tick stream"
                checked={liveAutoRefresh}
                onChange={(e) => {
                  setLiveAutoRefresh(e.currentTarget.checked);
                }}
                pb={6}
                aria-label="Auto-refresh"
              />
            </>
          ) : (
            <>
              <div>
                <Text size="sm" fw={500} mb={4}>
                  Timeframe
                </Text>
                <SegmentedControl
                  data={STORED_TIMEFRAMES}
                  value={timeframe}
                  onChange={(v) => {
                    resetPlayback();
                    setTimeframe(v);
                  }}
                  aria-label="Timeframe"
                />
              </div>
              <Select
                label="Strategy overlay"
                data={strategyOptions}
                value={strategy}
                onChange={handleStrategyChange}
                w={260}
                aria-label="Strategy overlay"
              />
              <Select
                label="History window"
                data={LIMIT_OPTIONS}
                value={limit}
                onChange={(v) => {
                  if (v) {
                    resetPlayback();
                    setLimit(v);
                  }
                }}
                w={130}
                aria-label="History window"
              />
              <Switch
                label="Show signals"
                checked={showSignals}
                onChange={(e) => {
                  setShowSignals(e.currentTarget.checked);
                }}
                pb={6}
                aria-label="Show signals"
              />
            </>
          )}
        </Group>
      </Card>

      <Group gap="lg" wrap="wrap" align="center">
        <Switch
          label="Show trading sessions"
          checked={showSessions}
          onChange={(e) => {
            setShowSessions(e.currentTarget.checked);
          }}
          aria-label="Show trading sessions"
        />
        <Switch
          label="Show news events"
          checked={showEvents}
          onChange={(e) => {
            setShowEvents(e.currentTarget.checked);
          }}
          aria-label="Show news events"
        />
        {showSessions && sessionData.length > 0 && (
          <Group gap="xs" aria-label="Session colours">
            {(Object.keys(SESSION_LABEL) as (keyof typeof SESSION_LABEL)[]).map(
              (k) => (
                <Badge
                  key={k}
                  variant="outline"
                  size="sm"
                  color="gray"
                  leftSection={
                    <span
                      aria-hidden="true"
                      style={{
                        width: 10,
                        height: 10,
                        borderRadius: 2,
                        background: SESSION_COLOR[k].replace(/0\.1\d/, "0.6"),
                      }}
                    />
                  }
                >
                  {SESSION_LABEL[k]}
                </Badge>
              ),
            )}
          </Group>
        )}
        {showEvents && (
          <Text size="xs" c="dimmed">
            Dots on the chart: !! big news, ! smaller news
          </Text>
        )}
      </Group>

      {mode === "live" && (
        <>
          {liveLoading && <Loading />}
          {liveError && (
            <ErrorNote
              message={liveError}
              hint="The broker price feed is not answering right now (it is normal at the weekend). Switch to Stored History to see saved prices, or press Refresh later."
            />
          )}
          {liveView?.warnings.map((w) => (
            <Alert key={w} color="yellow" variant="light" title="cTrader feed">
              <Text size="sm">{w}</Text>
            </Alert>
          ))}
          {!liveLoading && liveBars.length > 0 && (
            <Card withBorder radius="md" p="md">
              <CandleChart
                bars={liveBars}
                overlays={liveOverlays}
                markers={allMarkers}
                lines={tradeLines}
                sessions={sessionData}
                precision={liveView?.precision ?? 5}
                height={520}
                title={`${symbol} · ${liveTimeframe}${liveView?.strategy ? ` · ${liveView.strategy}` : ""} · ${liveBars.length} bars (${formatBarTime(liveBars[0]?.time ?? "")} → ${formatBarTime(liveBars.at(-1)?.time ?? "")})`}
                label={`${symbol} ${liveTimeframe} live price chart`}
              />
            </Card>
          )}
          {selectedStrategy && (
            <Card withBorder radius="md" p="md">
              <Group gap="xs" mb="xs">
                <Text fw={600}>{selectedStrategy.name}</Text>
                <Badge variant="light" size="sm">
                  {selectedStrategy.group}
                </Badge>
                <Badge variant="outline" size="sm">
                  {selectedStrategy.timeframe}
                </Badge>
              </Group>
              <Text size="sm" mb={4}>
                {selectedStrategy.source}
              </Text>
              <Text size="xs" c="dimmed">
                {selectedStrategy.summary}
              </Text>
            </Card>
          )}
        </>
      )}

      {mode === "stored" && (
        <>
          {chartApi.state.status === "loading" && <Loading />}
          {chartApi.state.status === "error" && (
            <ErrorNote message={chartApi.state.message} />
          )}

          {data &&
            data.warnings.map((w) => (
              <Alert key={w} color="yellow" variant="light" title="Heads up">
                <Group justify="space-between" wrap="wrap">
                  <Text size="sm">{w}</Text>
                  {data.bars.length === 0 && (
                    <Button
                      size="xs"
                      variant="light"
                      onClick={() => {
                        void navigate("/data");
                      }}
                    >
                      Open Market data
                    </Button>
                  )}
                </Group>
              </Alert>
            ))}

          {data && data.bars.length > 0 && (
            <>
              <Card withBorder radius="md" p="md">
                <CandleChart
                  bars={visibleBars}
                  overlays={visibleOverlays}
                  markers={allMarkers}
                  lines={tradeLines}
                  sessions={sessionData}
                  precision={data.precision}
                  height={480}
                  title={`${data.symbol} · ${data.timeframe}${data.strategy ? ` · ${data.strategy}` : ""}`}
                  label={`${data.symbol} ${data.timeframe} price chart`}
                />
              </Card>

              <Card withBorder radius="md" p="sm">
                <Group gap="sm" align="center" wrap="wrap">
                  <Button
                    size="xs"
                    variant={playing ? "filled" : "light"}
                    leftSection={
                      playing ? (
                        <IconPlayerPause size={14} />
                      ) : (
                        <IconPlayerPlay size={14} />
                      )
                    }
                    onClick={handleTogglePlay}
                    aria-label={playing ? "Pause replay" : "Play replay"}
                  >
                    {playing ? "Pause" : "Play replay"}
                  </Button>
                  <Button
                    size="xs"
                    variant="default"
                    leftSection={<IconPlayerSkipForward size={14} />}
                    onClick={handleStep}
                    disabled={effectiveCount >= totalBars && cursor !== null}
                    aria-label="Step forward"
                  >
                    Step +1
                  </Button>
                  <Button
                    size="xs"
                    variant="default"
                    leftSection={<IconRotateClockwise size={14} />}
                    onClick={handleReset}
                    aria-label="Reset replay"
                  >
                    Reset
                  </Button>
                  {cursor !== null && (
                    <Button size="xs" variant="subtle" onClick={handleShowAll}>
                      Show all
                    </Button>
                  )}
                  <SegmentedControl
                    size="xs"
                    data={SPEED_OPTIONS}
                    value={speed}
                    onChange={setSpeed}
                    aria-label="Replay speed"
                  />
                  <Slider
                    value={effectiveCount}
                    min={1}
                    max={totalBars}
                    onChange={(v) => {
                      setPlaying(false);
                      setCursor(v);
                    }}
                    style={{ flex: 1, minWidth: 140 }}
                    aria-label="Replay position"
                  />
                  <Badge
                    variant="light"
                    color={playing ? "teal" : "gray"}
                    size="sm"
                  >
                    Bar {effectiveCount} / {totalBars}
                    {cutoffTime ? ` · ${formatBarTime(cutoffTime)}` : ""}
                  </Badge>
                </Group>
              </Card>
            </>
          )}

          {selectedStrategy && (
            <Card withBorder radius="md" p="md">
              <Group justify="space-between" mb="xs" wrap="wrap">
                <Group gap="xs">
                  <Text fw={600}>{selectedStrategy.name}</Text>
                  <Badge variant="light" size="sm">
                    {selectedStrategy.group}
                  </Badge>
                  <Badge variant="outline" size="sm">
                    {selectedStrategy.timeframe}
                  </Badge>
                </Group>
              </Group>
              <Text size="sm" mb={4}>
                {selectedStrategy.source}
              </Text>
              <Text size="xs" c="dimmed">
                {selectedStrategy.summary}
              </Text>
            </Card>
          )}
        </>
      )}
    </Stack>
  );
}
