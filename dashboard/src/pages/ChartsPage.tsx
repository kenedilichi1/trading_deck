import {
  Alert,
  Badge,
  Button,
  Card,
  Group,
  SegmentedControl,
  Select,
  Stack,
  Text,
  Title,
} from "@mantine/core";
import { IconChartCandle, IconRefresh } from "@tabler/icons-react";
import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { api, type ChartBarsQuery } from "../api/client";
import { CandleChart, type ChartOverlay } from "../components/CandleChart";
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

export function ChartsPage() {
  const navigate = useNavigate();
  const [symbol, setSymbol] = useState("EURUSD");
  const [timeframe, setTimeframe] = useState<NonNullable<ChartBarsQuery["timeframe"]>>("H1");
  const [limit, setLimit] = useState("300");
  const [strategy, setStrategy] = useState<string>("");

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

  const overlays: ChartOverlay[] = (data?.overlays ?? []).map((o) => ({
    id: o.id,
    label: o.label,
    color: o.color,
    lineStyle: o.line_style,
    lineWidth: o.line_width,
    points: o.points,
  }));

  const handleStrategyChange = (value: string | null) => {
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

  return (
    <Stack gap="md">
      <Group justify="space-between" align="flex-end" wrap="wrap">
        <div>
          <Group gap="xs" align="center">
            <IconChartCandle size={24} />
            <Title order={2}>Charts</Title>
          </Group>
          <Text size="sm" c="dimmed">
            Inspect price movements with the exact indicators each strategy measures.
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
              if (v) setSymbol(v);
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
              onChange={setTimeframe}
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
              if (v) setLimit(v);
            }}
            w={130}
            aria-label="History window"
          />
        </Group>
      </Card>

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
        <Card withBorder radius="md" p="md">
          <CandleChart
            bars={data.bars}
            overlays={overlays}
            precision={data.precision}
            height={480}
            title={`${data.symbol} · ${data.timeframe}${data.strategy ? ` · ${data.strategy}` : ""}`}
            label={`${data.symbol} ${data.timeframe} price chart`}
          />
        </Card>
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
