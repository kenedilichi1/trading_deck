import {
  Alert,
  Badge,
  Button,
  Card,
  Group,
  SegmentedControl,
  Stack,
  Text,
  Title,
} from "@mantine/core";
import { IconRefresh } from "@tabler/icons-react";
import { useState } from "react";
import { CandleChart } from "@/components/CandleChart";
import { Empty, Loaded } from "@/components/States";
import {
  useCryptoLiveChart,
  type CryptoStreamState,
} from "@/features/crypto/hooks/useCryptoLiveChart";
import type { ApiState } from "@/types/apiState";
import type {
  CryptoBarsResponse,
  CryptoBarsSource,
  CryptoFetchTimeframe,
} from "@/types/crypto";
import { utcLabel } from "@/utils/utcLabel";

const CHART_SYMBOLS = [
  "BTCUSDT",
  "ETHUSDT",
  "SOLUSDT",
  "BTCUSDT_SPOT",
  "ETHUSDT_SPOT",
  "SOLUSDT_SPOT",
] as const;
const CHART_TIMEFRAMES: readonly CryptoFetchTimeframe[] = [
  "M15",
  "H1",
  "H4",
  "D1",
];

const STREAM_BADGE: Record<
  CryptoStreamState,
  { color: string; label: string }
> = {
  live: { color: "teal", label: "Streaming from Gate.io" },
  connecting: { color: "gray", label: "Connecting…" },
  error: { color: "red", label: "Stream retrying" },
};

function isTimeframe(value: string): value is CryptoFetchTimeframe {
  return value === "M15" || value === "H1" || value === "H4" || value === "D1";
}

function isBarsSource(value: string): value is CryptoBarsSource {
  return value === "live" || value === "stored";
}

function formatPrice(value: string, digits: number): string {
  const num = Number(value);
  return Number.isFinite(num) ? num.toFixed(digits) : value;
}

export function CryptoBarsChartCard({
  refreshKey = 0,
}: {
  refreshKey?: number;
}) {
  const [symbol, setSymbol] = useState<string>("BTCUSDT");
  const [timeframe, setTimeframe] = useState<CryptoFetchTimeframe>("H4");
  const [mode, setMode] = useState<CryptoBarsSource>("live");

  const chart = useCryptoLiveChart({
    symbol,
    timeframe,
    mode,
    refreshKey,
  });

  const chartState: ApiState<CryptoBarsResponse> = chart.loading
    ? { status: "loading" }
    : chart.error !== null
      ? { status: "error", message: chart.error }
      : chart.data !== null
        ? { status: "ready", data: chart.data }
        : { status: "loading" };

  return (
    <Card data-testid="crypto-bars-chart-card">
      <Stack gap="md">
        <Group justify="space-between" wrap="wrap" gap="sm">
          <Stack gap={2}>
            <Title order={4}>Candlestick chart</Title>
            <Text size="sm" c="dimmed">
              {mode === "live"
                ? "Live Gate.io candles and real-time SSE tick stream for perpetual and spot pairs."
                : "Stored local Gate.io OHLCV bars used for backtesting."}
            </Text>
          </Stack>
          <Group gap="sm" wrap="wrap">
            <SegmentedControl
              size="xs"
              aria-label="Chart source"
              value={mode}
              onChange={(v) => {
                if (isBarsSource(v)) setMode(v);
              }}
              data={[
                { label: "Live", value: "live" },
                { label: "Stored", value: "stored" },
              ]}
            />
            <SegmentedControl
              size="xs"
              aria-label="Chart symbol"
              value={symbol}
              onChange={setSymbol}
              data={CHART_SYMBOLS.map((s) => ({ label: s, value: s }))}
            />
            <SegmentedControl
              size="xs"
              aria-label="Chart timeframe"
              value={timeframe}
              onChange={(v) => {
                if (isTimeframe(v)) setTimeframe(v);
              }}
              data={CHART_TIMEFRAMES.map((tf) => ({ label: tf, value: tf }))}
            />
            <Button
              variant="light"
              size="xs"
              leftSection={<IconRefresh size={14} />}
              aria-label="Refresh chart"
              onClick={chart.reload}
            >
              Refresh
            </Button>
          </Group>
        </Group>

        <Loaded state={chartState}>
          {(data) => {
            const bars = chart.bars;
            const lastBar = bars.at(-1);
            const livePrice = chart.quote?.last ?? lastBar?.close ?? null;
            const priceColor =
              chart.quote?.dir === "up"
                ? "teal"
                : chart.quote?.dir === "down"
                  ? "red"
                  : undefined;
            const showStreamBadge = mode === "live" && data.source === "live";
            const streamBadge = STREAM_BADGE[chart.streamState];
            const showStreamError =
              mode === "live" &&
              chart.streamError !== null &&
              chart.streamError !== data.warning;

            return (
              <Stack gap="sm">
                {data.warning ? (
                  <Alert color="yellow" variant="light" role="status">
                    {data.warning}
                  </Alert>
                ) : null}
                {showStreamError ? (
                  <Alert color="yellow" variant="light" role="status">
                    {chart.streamError}
                  </Alert>
                ) : null}

                {bars.length === 0 ? (
                  <Empty>
                    {mode === "live"
                      ? `No live bars returned for ${data.symbol} ${data.timeframe}. Try clicking Refresh.`
                      : `Fetch Gate.io data below to download ${data.symbol} ${data.timeframe} bars.`}
                  </Empty>
                ) : (
                  <Stack gap="sm">
                    <Group justify="space-between" align="center" wrap="wrap" gap="xs">
                      {showStreamBadge && livePrice !== null ? (
                        <Group
                          gap="xs"
                          align="baseline"
                          wrap="wrap"
                          data-testid="crypto-live-quote"
                        >
                          <Text
                            fz="lg"
                            fw={700}
                            c={priceColor}
                            style={{ fontVariantNumeric: "tabular-nums" }}
                            aria-label="Live price"
                          >
                            {formatPrice(livePrice, data.digits)}
                          </Text>
                          {chart.quote?.bid && chart.quote.ask ? (
                            <Text
                              size="xs"
                              c="dimmed"
                              style={{ fontVariantNumeric: "tabular-nums" }}
                            >
                              Bid {formatPrice(chart.quote.bid, data.digits)} ·
                              Ask {formatPrice(chart.quote.ask, data.digits)}
                            </Text>
                          ) : null}
                        </Group>
                      ) : (
                        <span />
                      )}
                      <Group justify="flex-end" gap="xs" wrap="wrap">
                        {showStreamBadge ? (
                          <Badge
                            size="sm"
                            variant="light"
                            color={streamBadge.color}
                          >
                            {streamBadge.label}
                          </Badge>
                        ) : (
                          <Badge size="sm" variant="light" color="gray">
                            STORED
                          </Badge>
                        )}
                        <Badge size="sm" variant="light" color="gray">
                          {bars.length} bars
                          {lastBar ? ` · ${utcLabel(lastBar.time)}` : ""}
                        </Badge>
                      </Group>
                    </Group>
                    <CandleChart
                      key={`${data.symbol}-${data.timeframe}-${mode}-${data.source}`}
                      bars={bars}
                      precision={data.digits}
                      height={360}
                      title={`${data.symbol} · ${data.timeframe}`}
                      label={`${data.symbol} ${data.timeframe} candlestick chart`}
                    />
                  </Stack>
                )}
              </Stack>
            );
          }}
        </Loaded>
      </Stack>
    </Card>
  );
}
