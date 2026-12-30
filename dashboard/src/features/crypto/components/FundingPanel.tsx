import {
  Alert,
  Button,
  Card,
  Group,
  SegmentedControl,
  SimpleGrid,
  Stack,
  Table,
  Text,
  Title,
} from "@mantine/core";
import { notifications } from "@mantine/notifications";
import { IconCheck, IconDownload } from "@tabler/icons-react";
import { useState } from "react";
import { api } from "@/api/client";
import { Empty, Loaded } from "@/components/States";
import { Stat } from "@/components/ui/Layout";
import { useApi } from "@/hooks/useApi";
import type { CryptoFetchTimeframe, CryptoFundingResponse } from "@/types/crypto";
import { utcLabel } from "@/utils/utcLabel";

const PERP_SYMBOLS = ["BTCUSDT", "ETHUSDT"] as const;
const FETCH_TIMEFRAMES: readonly CryptoFetchTimeframe[] = ["H1", "H4", "D1"];

function formatRate(value: number | null, decimals: number): string {
  if (value === null || !Number.isFinite(value)) return "—";
  const sign = value > 0 ? "+" : "";
  return `${sign}${value.toFixed(decimals)}%`;
}

export function FundingPanel({
  hasSession,
  onFetched,
}: {
  hasSession: boolean;
  onFetched: () => void;
}) {
  const [symbol, setSymbol] = useState<string>("BTCUSDT");
  const [timeframe, setTimeframe] = useState<CryptoFetchTimeframe>("H4");
  const [fetching, setFetching] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const fundingApi = useApi<CryptoFundingResponse>(
    () => api.cryptoFunding(symbol, 50),
    `crypto-funding:${symbol}`,
  );

  const handleFetch = async () => {
    setFetching(true);
    setError(null);
    try {
      const job = await api.fetchCryptoData({
        symbol,
        timeframe,
        days: 30,
        include_spot: true,
      });
      notifications.show({
        color: "teal",
        icon: <IconCheck size={16} />,
        title: "Gate.io data fetch queued",
        message: `Fetching ${symbol} ${timeframe} perp + spot bars and funding history (job ${job.id}).`,
      });
      fundingApi.reload();
      onFetched();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setFetching(false);
    }
  };

  return (
    <Card data-testid="crypto-funding-panel">
      <Stack gap="md">
        <Group justify="space-between" wrap="wrap" gap="sm">
          <Stack gap={2}>
            <Title order={4}>Funding rates (8h perpetual)</Title>
            <Text size="sm" c="dimmed">
              Positive funding means longs pay shorts; annualized assumes three
              8-hour intervals per day.
            </Text>
          </Stack>
          <Group gap="sm" wrap="wrap">
            <SegmentedControl
              size="xs"
              aria-label="Funding symbol"
              value={symbol}
              onChange={setSymbol}
              data={PERP_SYMBOLS.map((s) => ({ label: s, value: s }))}
            />
            <SegmentedControl
              size="xs"
              aria-label="Fetch timeframe"
              value={timeframe}
              onChange={(v) => {
                if (v === "H1" || v === "H4" || v === "D1") setTimeframe(v);
              }}
              data={FETCH_TIMEFRAMES.map((tf) => ({ label: tf, value: tf }))}
            />
            <Button
              size="sm"
              variant="light"
              leftSection={<IconDownload size={16} />}
              loading={fetching}
              disabled={!hasSession}
              onClick={() => {
                void handleFetch();
              }}
            >
              Fetch Gate.io data
            </Button>
          </Group>
        </Group>

        {error && (
          <Alert color="red" variant="light" role="alert">
            {error}
          </Alert>
        )}

        <Loaded state={fundingApi.state}>
          {(funding) => (
            <Stack gap="md">
              <SimpleGrid cols={{ base: 1, sm: 3 }} spacing="md">
                <Stat
                  label="Latest 8h rate"
                  value={formatRate(funding.latest_rate_pct, 4)}
                />
                <Stat
                  label="Latest annualized"
                  value={formatRate(funding.latest_annualized_pct, 2)}
                />
                <Stat
                  label="Average annualized"
                  value={formatRate(funding.avg_annualized_pct, 2)}
                  hint={`${funding.count} stored funding intervals`}
                />
              </SimpleGrid>

              {funding.items.length === 0 ? (
                <Empty>
                  No funding history stored for {funding.symbol} yet. Click
                  Fetch Gate.io data above to download it.
                </Empty>
              ) : (
                <Table.ScrollContainer minWidth={460}>
                  <Table striped highlightOnHover verticalSpacing="xs">
                    <Table.Thead>
                      <Table.Tr>
                        <Table.Th>Time (UTC)</Table.Th>
                        <Table.Th ta="right">8h rate</Table.Th>
                        <Table.Th ta="right">Annualized</Table.Th>
                      </Table.Tr>
                    </Table.Thead>
                    <Table.Tbody>
                      {funding.items.map((item) => (
                        <Table.Tr key={item.funding_time}>
                          <Table.Td className="num">
                            {utcLabel(item.funding_time)}
                          </Table.Td>
                          <Table.Td ta="right" className="num">
                            {formatRate(item.rate_pct, 4)}
                          </Table.Td>
                          <Table.Td ta="right" className="num">
                            {formatRate(item.annualized_pct, 2)}
                          </Table.Td>
                        </Table.Tr>
                      ))}
                    </Table.Tbody>
                  </Table>
                </Table.ScrollContainer>
              )}
            </Stack>
          )}
        </Loaded>
      </Stack>
    </Card>
  );
}
