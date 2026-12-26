import { Alert, Button, Card, Group, Stack, Text } from "@mantine/core";
import { useMemo, useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { api, type ChartBarsQuery, type LiveTimeframe } from "@/api/client";
import {
  CandleChart,
  type ChartMarker,
  type ChartOverlay,
} from "@/components/CandleChart";
import { ErrorNote, Loading } from "@/components/States";
import { describeFreshness, describeStoredHistory } from "@/lib/freshness";
import { strategyMeta } from "@/lib/plainEnglish";
import { sessionBands } from "@/lib/sessions";
import { useNow } from "@/lib/useNow";
import { useApi } from "@/lib/useApi";
import { ChartHeader } from "./charts/ChartHeader";
import { LiveControls, StoredControls } from "./charts/ChartControls";
import { EventList } from "./charts/EventList";
import {
  LIVE_TIMEFRAMES,
  STORED_TIMEFRAMES,
  formatBarTime,
  initialChartState,
} from "./charts/helpers";
import { ReplayControls } from "./charts/ReplayControls";
import { StrategyCard } from "./charts/StrategyCard";
import { useChartOverlays } from "./charts/useChartOverlays";
import { useLiveChart } from "./charts/useLiveChart";
import { useReplay } from "./charts/useReplay";
import { useTimeframeKeys } from "./charts/useTimeframeKeys";
import { ViewToggles } from "./charts/ViewToggles";

type StoredTf = NonNullable<ChartBarsQuery["timeframe"]>;
const FALLBACK_PAIRS = [{ label: "EURUSD", value: "EURUSD" }];
const STORED_STRATEGY_TFS: readonly string[] = ["M15", "H1", "H4", "D1"];

const toOverlays = (
  overlays: {
    id: string;
    label: string;
    color: string;
    line_style: ChartOverlay["lineStyle"];
    line_width: ChartOverlay["lineWidth"];
    points: { time: string; value: number }[];
  }[],
  cutoff: string | null,
): ChartOverlay[] =>
  overlays.map((o) => ({
    id: o.id,
    label: o.label,
    color: o.color,
    lineStyle: o.line_style,
    lineWidth: o.line_width,
    points:
      cutoff === null ? o.points : o.points.filter((pt) => pt.time <= cutoff),
  }));

export function ChartsPage({
  defaultMode = "live",
}: { defaultMode?: "stored" | "live" } = {}) {
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const initial = initialChartState(searchParams);

  const [mode, setMode] = useState<"stored" | "live">(defaultMode);
  const [symbol, setSymbol] = useState(initial.symbol);
  const [timeframe, setTimeframe] = useState<StoredTf>(initial.storedTimeframe);
  const [liveTimeframe, setLiveTimeframe] = useState<LiveTimeframe>(
    initial.liveTimeframe,
  );
  const [limit, setLimit] = useState("300");
  const [strategy, setStrategy] = useState(initial.strategy);
  const [indicators, setIndicators] = useState<string[]>([]);
  const [showSignals, setShowSignals] = useState(true);
  const [showSessions, setShowSessions] = useState(true);
  const [showEvents, setShowEvents] = useState(true);
  const [autoRefresh, setAutoRefresh] = useState(true);
  const now = useNow(60_000);

  const live = useLiveChart({
    enabled: mode === "live",
    symbol,
    timeframe: liveTimeframe,
    strategy,
    indicators,
    autoRefresh,
  });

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
    mode === "stored"
      ? `charts:${symbol}:${timeframe}:${limit}:${strategy}`
      : "charts:live-paused",
  );
  const data = chartApi.state.status === "ready" ? chartApi.state.data : null;
  const replay = useReplay(data?.bars.length ?? 0);

  useTimeframeKeys(
    mode === "live" ? LIVE_TIMEFRAMES.length : STORED_TIMEFRAMES.length,
    (index) => {
      if (mode === "live") {
        const next = LIVE_TIMEFRAMES[index];
        if (next) setLiveTimeframe(next.value);
        return;
      }
      const next = STORED_TIMEFRAMES[index];
      if (next) {
        replay.resetPlayback();
        setTimeframe(next.value);
      }
    },
  );

  const visibleBars = useMemo(
    () => data?.bars.slice(0, replay.effectiveCount) ?? [],
    [data, replay.effectiveCount],
  );
  const cutoffTime = visibleBars.at(-1)?.time ?? null;
  const replaying = replay.cursor !== null;
  const visibleOverlays = useMemo(
    () =>
      data ? toOverlays(data.overlays, replaying ? cutoffTime : null) : [],
    [data, replaying, cutoffTime],
  );
  const signalMarkers: ChartMarker[] = useMemo(() => {
    if (!data || !showSignals) return [];
    const all = data.markers ?? [];
    return replaying && cutoffTime !== null
      ? all.filter((m) => m.time <= cutoffTime)
      : all;
  }, [data, showSignals, replaying, cutoffTime]);
  const liveOverlays = useMemo(
    () => toOverlays(live.view?.overlays ?? [], null),
    [live.view?.overlays],
  );

  const shownBars = mode === "live" ? live.bars : visibleBars;
  const shownTimeframe = mode === "live" ? liveTimeframe : timeframe;
  const sessionData = useMemo(
    () => (showSessions ? sessionBands(shownBars, shownTimeframe) : []),
    [showSessions, shownBars, shownTimeframe],
  );
  const overlays = useChartOverlays(
    symbol,
    shownBars,
    shownTimeframe,
    showEvents,
  );
  const allMarkers = useMemo(
    () => [...signalMarkers, ...overlays.markers],
    [signalMarkers, overlays.markers],
  );

  const freshness =
    mode === "live"
      ? describeFreshness(live.bars.at(-1)?.time ?? null, now, liveTimeframe)
      : describeStoredHistory(data?.bars.at(-1)?.time ?? null, now);
  const lastClose =
    (mode === "live" ? live.bars : (data?.bars ?? [])).at(-1)?.close ?? null;
  const headerPrice =
    mode === "live" ? (live.quote?.bid ?? lastClose) : lastClose;

  const available = mode === "live" ? live.view : data;
  const pairOptions =
    available?.available_pairs.map((p) => ({ label: p, value: p })) ??
    FALLBACK_PAIRS;
  const strategies = available?.available_strategies ?? [];
  const strategyOptions = [
    { label: "Price only (no strategy)", value: "" },
    ...strategies.map((s) => ({
      label: `${strategyMeta(s.name).title} (${s.timeframe})`,
      value: s.name,
    })),
  ];
  const selectedStrategy = strategies.find((s) => s.name === strategy) ?? null;

  const changeSymbol = (next: string) => {
    replay.resetPlayback();
    live.clearQuote();
    setSymbol(next);
  };
  const changeStoredStrategy = (value: string | null) => {
    replay.resetPlayback();
    const next = value ?? "";
    setStrategy(next);
    const meta = data?.available_strategies.find((s) => s.name === next);
    if (meta && STORED_STRATEGY_TFS.includes(meta.timeframe))
      setTimeframe(meta.timeframe as StoredTf);
  };
  const changeMode = (next: "live" | "stored") => {
    replay.resetPlayback();
    setMode(next);
  };
  const refresh = () => {
    if (mode === "live") void live.refresh();
    else chartApi.reload();
  };

  const common = {
    symbol,
    pairOptions,
    onSymbol: changeSymbol,
    strategy,
    strategyOptions,
  };

  return (
    <Stack gap="md">
      <ChartHeader
        symbol={symbol}
        timeframe={shownTimeframe}
        price={headerPrice}
        precision={
          mode === "live" ? (live.view?.precision ?? 5) : (data?.precision ?? 5)
        }
        freshness={freshness}
        mode={mode}
        stream={live.streamState}
        onMode={changeMode}
        onRefresh={refresh}
      />

      {mode === "live" ? (
        <LiveControls
          {...common}
          timeframe={liveTimeframe}
          onTimeframe={setLiveTimeframe}
          onStrategy={setStrategy}
          indicators={indicators}
          onIndicators={setIndicators}
          canLoadOlder={live.bars.length > 0}
          loadingOlder={live.loadingOlder}
          onLoadOlder={() => void live.loadOlder()}
          autoRefresh={autoRefresh}
          onAutoRefresh={setAutoRefresh}
        />
      ) : (
        <StoredControls
          {...common}
          timeframe={timeframe}
          onTimeframe={(tf) => {
            replay.resetPlayback();
            setTimeframe(tf);
          }}
          onStrategy={changeStoredStrategy}
          limit={limit}
          onLimit={(v) => {
            replay.resetPlayback();
            setLimit(v);
          }}
          showSignals={showSignals}
          onShowSignals={setShowSignals}
        />
      )}

      <ViewToggles
        showSessions={showSessions}
        showEvents={showEvents}
        sessionsDrawn={sessionData.length > 0}
        onSessions={setShowSessions}
        onEvents={setShowEvents}
      />

      {mode === "live" ? (
        <>
          {live.loading && <Loading />}
          {live.error && (
            <ErrorNote
              message={live.error}
              hint="The broker price feed is not answering right now (it is normal at the weekend). Switch to Stored History to see saved prices, or press Refresh later."
            />
          )}
          {live.view?.warnings.map((w) => (
            <Alert key={w} color="yellow" variant="light" title="cTrader feed">
              <Text size="sm">{w}</Text>
            </Alert>
          ))}
          {!live.loading && live.bars.length > 0 && (
            <Card withBorder radius="md" p="md">
              <CandleChart
                bars={live.bars}
                overlays={liveOverlays}
                markers={allMarkers}
                lines={overlays.lines}
                sessions={sessionData}
                sessionTimeframe={shownTimeframe}
                precision={live.view?.precision ?? 5}
                height={520}
                title={`${symbol} · ${liveTimeframe}${live.view?.strategy ? ` · ${live.view.strategy}` : ""} · ${live.bars.length} bars (${formatBarTime(live.bars[0]?.time ?? "")} → ${formatBarTime(live.bars.at(-1)?.time ?? "")})`}
                label={`${symbol} ${liveTimeframe} live price chart`}
              />
            </Card>
          )}
          {!live.loading && live.bars.length > 0 && (
            <EventList events={overlays.events} />
          )}
        </>
      ) : (
        <>
          {chartApi.state.status === "loading" && <Loading />}
          {chartApi.state.status === "error" && (
            <ErrorNote message={chartApi.state.message} />
          )}
          {data?.warnings.map((w) => (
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
                  lines={overlays.lines}
                  sessions={sessionData}
                  sessionTimeframe={shownTimeframe}
                  precision={data.precision}
                  height={480}
                  title={`${data.symbol} · ${data.timeframe}${data.strategy ? ` · ${data.strategy}` : ""}`}
                  label={`${data.symbol} ${data.timeframe} price chart`}
                />
              </Card>
              <EventList events={overlays.events} />
              <ReplayControls
                playing={replay.playing}
                speed={replay.speed}
                onSpeed={replay.setSpeed}
                cursor={replay.cursor}
                effectiveCount={replay.effectiveCount}
                totalBars={data.bars.length}
                cutoffTime={cutoffTime}
                onTogglePlay={replay.togglePlay}
                onStep={replay.step}
                onReset={replay.reset}
                onShowAll={replay.showAll}
                onSeek={replay.seek}
              />
            </>
          )}
        </>
      )}
      {selectedStrategy && <StrategyCard strategy={selectedStrategy} />}
    </Stack>
  );
}
