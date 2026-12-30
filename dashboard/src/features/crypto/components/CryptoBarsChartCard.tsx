import {
  Badge,
  Card,
  Group,
  SegmentedControl,
  Stack,
  Text,
  Title,
} from "@mantine/core";
import { useState } from "react";
import { api } from "@/api/client";
import { CandleChart } from "@/components/CandleChart";
import { Empty, Loaded } from "@/components/States";
import { useApi } from "@/hooks/useApi";
import type { CryptoBarsResponse, CryptoFetchTimeframe } from "@/types/crypto";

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

export function CryptoBarsChartCard({
  refreshKey = 0,
}: {
  refreshKey?: number;
}) {
  const [symbol, setSymbol] = useState<string>("BTCUSDT");
  const [timeframe, setTimeframe] = useState<CryptoFetchTimeframe>("H4");

  const barsApi = useApi<CryptoBarsResponse>(
    () => api.cryptoBars(symbol, timeframe, 500),
    `crypto-bars:${symbol}:${timeframe}:${refreshKey}`,
  );

  return (
    <Card data-testid="crypto-bars-chart-card">
      <Stack gap="md">
        <Group justify="space-between" wrap="wrap" gap="sm">
          <Stack gap={2}>
            <Title order={4}>Candlestick chart</Title>
            <Text size="sm" c="dimmed">
              Stored Gate.io OHLCV bars for perpetual and spot pairs.
            </Text>
          </Stack>
          <Group gap="sm" wrap="wrap">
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
          </Group>
        </Group>

        <Loaded state={barsApi.state}>
          {(data) =>
            data.bars.length === 0 ? (
              <Empty>
                Fetch Gate.io data below to download {data.symbol}{" "}
                {data.timeframe} bars.
              </Empty>
            ) : (
              <Stack gap="sm">
                <Group justify="flex-end">
                  <Badge size="sm" variant="light" color="gray">
                    {data.count} bars
                  </Badge>
                </Group>
                <CandleChart
                  key={`${data.symbol}-${data.timeframe}`}
                  bars={data.bars}
                  precision={data.digits}
                  height={360}
                  title={`${data.symbol} · ${data.timeframe}`}
                  label={`${data.symbol} ${data.timeframe} candlestick chart`}
                />
              </Stack>
            )
          }
        </Loaded>
      </Stack>
    </Card>
  );
}
