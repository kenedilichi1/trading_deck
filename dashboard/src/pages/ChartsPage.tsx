import {
  Alert,
  Badge,
  Button,
  Card,
  Group,
  SegmentedControl,
  Select,
  Slider,
  Stack,
  Switch,
  Text,
  Title,
} from "@mantine/core";
import {
  IconChartCandle,
  IconPlayerPause,
  IconPlayerPlay,
  IconPlayerSkipForward,
  IconRefresh,
  IconRotateClockwise,
} from "@tabler/icons-react";
import { useEffect, useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import { api, type ChartBarsQuery } from "../api/client";
import { CandleChart, type ChartMarker, type ChartOverlay } from "../components/CandleChart";
import { ErrorNote, Loading } from "../components/States";
import { useApi } from "../lib/useApi";

const TIMEFRAMES: { label: string; value: NonNullable<ChartBarsQuery["timeframe"]> }[] = [
  { label: "M15", value: "M15" },
  { label: "H1", value: "H1" },
  { label: "H4", value: "H4" },
  { label: "D1", value: "D1" },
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

export function ChartsPage() {
  const navigate = useNavigate();
  const [symbol, setSymbol] = useState("EURUSD");
  const [timeframe, setTimeframe] = useState<NonNullable<ChartBarsQuery["timeframe"]>>("H1");
  const [limit, setLimit] = useState("300");
  const [strategy, setStrategy] = useState<string>("");
  const [showSignals, setShowSignals] = useState(true);

  // Replay playback state (null cursor = show full loaded history)
  const [playing, setPlaying] = useState(false);
  const [speed, setSpeed] = useState("2");
  const [cursor, setCursor] = useState<number | null>(null);

  const queryKey = `charts:${symbol}:${timeframe}:${limit}:${strategy}`;
  const chartApi = useApi(
    () =>
      api.chartBars({
        symbol,
        timeframe,
        limit: Number(limit),
        ...(strategy ? { strategy } : {}),
      }),
    queryKey,
  );

  const data = chartApi.state.status === "ready" ? chartApi.state.data : null;
  const totalBars = data?.bars.length ?? 0;

  const resetPlayback = () => {
    setPlaying(false);
    setCursor(null);
  };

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

  const effectiveCount = cursor === null ? totalBars : Math.max(1, Math.min(cursor, totalBars));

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
      // Strict point-in-time slice so replay playback has zero lookahead.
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

  const pairOptions = (data?.available_pairs ?? ["EURUSD"]).map((p) => ({
    label: p,
    value: p,
  }));
  const strategyOptions = [
    { label: "Price only (no strategy)", value: "" },
    ...(data?.available_strategies ?? []).map((s) => ({
      label: `${s.name} (${s.timeframe})`,
      value: s.name,
    })),
  ];

  const selectedStrategy = data?.available_strategies.find((s) => s.name === strategy) ?? null;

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
        <div>
          <Group gap="xs" align="center">
            <IconChartCandle size={24} />
            <Title order={2}>Charts</Title>
          </Group>
          <Text size="sm" c="dimmed">
            Inspect price movements with the exact indicators each strategy measures. Use Replay
            playback to watch bars form until live cTrader streaming is connected.
          </Text>
        </div>
        <Button
          variant="light"
          size="xs"
          leftSection={<IconRefresh size={14} />}
          onClick={chartApi.reload}
        >
          Refresh
        </Button>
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
                setSymbol(v);
              }
            }}
            w={130}
            aria-label="Pair"
          />
          <div>
            <Text size="sm" fw={500} mb={4}>
              Timeframe
            </Text>
            <SegmentedControl
              data={TIMEFRAMES}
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
        </Group>
      </Card>

      {chartApi.state.status === "loading" && <Loading />}
      {chartApi.state.status === "error" && <ErrorNote message={chartApi.state.message} />}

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
              markers={visibleMarkers}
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
                  playing ? <IconPlayerPause size={14} /> : <IconPlayerPlay size={14} />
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
              <Badge variant="light" color={playing ? "teal" : "gray"} size="sm">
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
    </Stack>
  );
}
