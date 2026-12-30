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
import { api } from "@/api/client";
import { CandleChart } from "@/components/CandleChart";
import { Empty, Loaded } from "@/components/States";
import { useApi } from "@/hooks/useApi";
import type {
  CryptoBarsResponse,
  CryptoBarsSource,
  CryptoFetchTimeframe,
} from "@/types/crypto";
import { utcLabel } from "@/utils/utcLabel";

const CHART_SYMBOLS = [
  "BTCUSDT",
  "ETHUSDT",
  "BTCUSDT_SPOT",
  "ETHUSDT_SPOT",
] as const;
const CHART_TIMEFRAMES: readonly CryptoFetchTimeframe[] = [
  "M15",
  "H1",
  "H4",
  "D1",
];

function isTimeframe(value: string): value is CryptoFetchTimeframe {
  return value === "M15" || value === "H1" || value === "H4" || value === "D1";
}

function isBarsSource(value: string): value is CryptoBarsSource {
  return value === "live" || value === "stored";
}

export function CryptoBarsChartCard({
  refreshKey = 0,
}: {
  refreshKey?: number;
}) {
  const [symbol, setSymbol] = useState<string>("BTCUSDT");
  const [timeframe, setTimeframe] = useState<CryptoFetchTimeframe>("H4");
  const [mode, setMode] = useState<CryptoBarsSource>("live");

  const barsApi = useApi<CryptoBarsResponse>(
    () => api.cryptoBars(symbol, timeframe, 500, mode),
    mode === "live"
      ? `crypto-bars:${symbol}:${timeframe}:live`
      : `crypto-bars:${symbol}:${timeframe}:stored:${refreshKey}`,
    mode === "live" ? 5_000 : undefined,
  );

  return (
    <Card data-testid="crypto-bars-chart-card">
      <Stack gap="md">
        <Group justify="space-between" wrap="wrap" gap="sm">
          <Stack gap={2}>
            <Title order={4}>Candlestick chart</Title>
            <Text size="sm" c="dimmed">
              {mode === "live"
                ? "Live Gate.io candles (auto-refreshing every 5s) for perpetual and spot pairs."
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
              onClick={barsApi.reload}
            >
              Refresh
            </Button>
          </Group>
        </Group>

        <Loaded state={barsApi.state}>
          {(data) => {
            const lastBar = data.bars.at(-1);
            return (
              <Stack gap="sm">
                {data.warning ? (
                  <Alert color="yellow" variant="light" role="status">
                    {data.warning}
                  </Alert>
                ) : null}

                {data.bars.length === 0 ? (
                  <Empty>
                    {mode === "live"
                      ? `No live bars returned for ${data.symbol} ${data.timeframe}. Try clicking Refresh.`
                      : `Fetch Gate.io data below to download ${data.symbol} ${data.timeframe} bars.`}
                  </Empty>
                ) : (
                  <Stack gap="sm">
                    <Group justify="flex-end" gap="xs">
                      <Badge
                        size="sm"
                        variant="light"
                        color={data.source === "live" ? "teal" : "gray"}
                      >
                        {data.source === "live" ? "LIVE · Gate.io" : "STORED"}
                      </Badge>
                      <Badge size="sm" variant="light" color="gray">
                        {data.count} bars
                        {lastBar ? ` · ${utcLabel(lastBar.time)}` : ""}
                      </Badge>
                    </Group>
                    <CandleChart
                      key={`${data.symbol}-${data.timeframe}-${mode}-${data.source}`}
                      bars={data.bars}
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
