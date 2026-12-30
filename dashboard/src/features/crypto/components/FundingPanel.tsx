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
import { useEffect, useRef, useState } from "react";
import { api } from "@/api/client";
import { Empty, Loaded } from "@/components/States";
import { Stat } from "@/components/ui/Layout";
import { useApi } from "@/hooks/useApi";
import type { Job } from "@/types/api";
import type { CryptoFetchTimeframe, CryptoFundingResponse } from "@/types/crypto";
import { utcLabel } from "@/utils/utcLabel";

const PERP_SYMBOLS = ["BTCUSDT", "ETHUSDT", "SOLUSDT"] as const;
const FETCH_TIMEFRAMES: readonly CryptoFetchTimeframe[] = ["M15", "H1", "H4", "D1"];
const POLL_INTERVAL_MS = 500;
const MAX_POLL_ATTEMPTS = 60;

function isTerminal(status: Job["status"]): boolean {
  return status === "done" || status === "failed" || status === "cancelled";
}

async function pollFetchUntilTerminal(
  initial: Job,
  isMounted: () => boolean,
): Promise<Job> {
  if (isTerminal(initial.status)) return initial;
  let latest = initial;
  for (let attempt = 0; attempt < MAX_POLL_ATTEMPTS; attempt += 1) {
    await new Promise((resolve) => setTimeout(resolve, POLL_INTERVAL_MS));
    if (!isMounted()) return latest;
    const jobs = await api.jobs(20);
    const match = jobs.find((j) => j.id === initial.id);
    if (match) {
      latest = match;
      if (isTerminal(match.status)) return match;
    }
  }
  return latest;
}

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
  const mountedRef = useRef(true);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  const fundingApi = useApi<CryptoFundingResponse>(
    () => api.cryptoFunding(symbol, 50),
    `crypto-funding:${symbol}`,
  );

  const handleFetch = async () => {
    setFetching(true);
    setError(null);
    try {
      const submitted = await api.fetchCryptoData({
        symbol,
        timeframe,
        days: 30,
        include_spot: true,
      });
      notifications.show({
        color: "teal",
        icon: <IconCheck size={16} />,
        title: "Gate.io data fetch queued",
        message: `Fetching ${symbol} ${timeframe} perp + spot bars and funding history (job ${submitted.id}).`,
      });
      const finalJob = await pollFetchUntilTerminal(
        submitted,
        () => mountedRef.current,
      );
      if (!mountedRef.current) return;
      if (finalJob.status === "failed" || finalJob.status === "cancelled") {
        setError(finalJob.error ?? `Gate.io data fetch ${finalJob.status}.`);
      } else if (!isTerminal(finalJob.status)) {
        setError(
          `Gate.io data fetch is still ${finalJob.status} (job ${finalJob.id}). Check Activity for progress.`,
        );
      } else {
        fundingApi.reload();
        onFetched();
      }
    } catch (e) {
      if (!mountedRef.current) return;
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      if (mountedRef.current) setFetching(false);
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
              onChange={setTimeframe}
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
