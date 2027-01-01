import { Money } from "@/components/ui/Numbers";
import { strategyMeta, timeframeWords } from "@/utils/plainEnglish";
import { PageHeader } from "@/components/ui/Layout";
import {
  Alert,
  Badge,
  Button,
  Card,
  Group,
  Select,
  SimpleGrid,
  Stack,
  Table,
  Tabs,
  Text,
  Title,
} from "@mantine/core";
import {
  IconChartCandle,
  IconCheck,
  IconDatabase,
  IconRefresh,
  IconX,
} from "@tabler/icons-react";
import { useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { api } from "@/api/client";
import { ErrorNote, Loading } from "@/components/States";
import { ResearchHonestyCard } from "@/features/research/components/ResearchHonestyCard";
import { useApi } from "@/hooks/useApi";

const WINDOW_OPTIONS = [
  { value: "500", label: "500 bars" },
  { value: "1000", label: "1,000 bars" },
  { value: "2000", label: "2,000 bars" },
  { value: "5000", label: "5,000 bars" },
];

export function ResearchLabPage() {
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const [symbol, setSymbol] = useState(
    searchParams.get("symbol")?.trim().toUpperCase() || "EURUSD",
  );
  const [strategy, setStrategy] = useState(
    searchParams.get("strategy")?.trim() || "london_breakout",
  );
  const [limit, setLimit] = useState("1000");

  const queryKey = `research-stress:${symbol}:${strategy}:${limit}`;
  const stressApi = useApi(
    () => api.researchStress({ symbol, strategy, limit: Number(limit) }),
    queryKey,
  );

  const data = stressApi.state.status === "ready" ? stressApi.state.data : null;
  const pairOptions = (data?.available_pairs ?? ["EURUSD"]).map((p) => ({
    label: p,
    value: p,
  }));
  const strategyOptions = (data?.available_strategies ?? []).map((s) => ({
    value: s.name,
    label: `${strategyMeta(s.name).title} (${timeframeWords(s.timeframe)}${s.group === "inbox" ? " · your own" : ""})`,
  }));

  return (
    <Stack gap="md">
      <PageHeader
        title="Research lab"
        description="Stress-test strategies against escalating slippage and commission, and inspect Monte Carlo drawdown risk before trusting any result."
        actions={
          <Group gap="xs">
            <Button
              variant="light"
              size="xs"
              leftSection={<IconChartCandle size={14} />}
              onClick={() => {
                void navigate("/charts");
              }}
            >
              Charts
            </Button>
            <Button
              variant="light"
              size="xs"
              leftSection={<IconDatabase size={14} />}
              onClick={() => {
                void navigate("/data");
              }}
            >
              Market data
            </Button>
            <Button
              variant="light"
              size="xs"
              leftSection={<IconRefresh size={14} />}
              onClick={stressApi.reload}
            >
              Refresh
            </Button>
          </Group>
        }
      />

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
          <Select
            label="Strategy"
            data={
              strategyOptions.length > 0
                ? strategyOptions
                : [{ value: strategy, label: strategy }]
            }
            value={strategy}
            onChange={(v) => {
              if (v) setStrategy(v);
            }}
            w={340}
            aria-label="Strategy"
          />
          <Select
            label="History window"
            data={WINDOW_OPTIONS}
            value={limit}
            onChange={(v) => {
              if (v) setLimit(v);
            }}
            w={150}
            aria-label="History window"
          />
          {data?.timeframe && (
            <Badge variant="light" color="gray" mb={6}>
              {data.timeframe} · {data.bars_used.toLocaleString()} bars
            </Badge>
          )}
        </Group>
      </Card>

      <ResearchHonestyCard strategy={strategy} />

      {stressApi.state.status === "loading" && <Loading />}
      {stressApi.state.status === "error" && (
        <ErrorNote message={stressApi.state.message} />
      )}

      {data &&
        data.warnings.map((w) => (
          <Alert key={w} color="yellow" variant="light" title="Heads up">
            <Group justify="space-between" wrap="wrap">
              <Text size="sm">{w}</Text>
              <Button
                size="xs"
                variant="light"
                onClick={() => {
                  void navigate("/data");
                }}
              >
                Open Market data
              </Button>
            </Group>
          </Alert>
        ))}

      {data && data.scenarios.length > 0 && (
        <Card withBorder radius="md" p="md">
          <Stack gap="xs">
            <Title order={4}>Cost stress scenarios</Title>
            <Text size="xs" c="dimmed">
              A strategy is marked <strong>Survives</strong> when net return
              stays at or above 0% under that scenario&apos;s costs.
            </Text>
            <Table.ScrollContainer minWidth={680}>
              <Table striped highlightOnHover verticalSpacing="xs">
                <Table.Thead>
                  <Table.Tr>
                    <Table.Th>Scenario</Table.Th>
                    <Table.Th ta="right">Slippage (pips)</Table.Th>
                    <Table.Th ta="right">Comm / lot</Table.Th>
                    <Table.Th ta="right">Trades</Table.Th>
                    <Table.Th ta="right">Win rate</Table.Th>
                    <Table.Th ta="right">Net return</Table.Th>
                    <Table.Th ta="right">Average per trade (R)</Table.Th>
                    <Table.Th ta="right">Worst drop</Table.Th>
                    <Table.Th ta="right">Profit factor</Table.Th>
                    <Table.Th ta="center">Status</Table.Th>
                  </Table.Tr>
                </Table.Thead>
                <Table.Tbody>
                  {data.scenarios.map((sc) => (
                    <Table.Tr key={sc.name}>
                      <Table.Td fw={500}>{sc.label}</Table.Td>
                      <Table.Td ta="right">
                        {sc.slippage_pips.toFixed(2)}
                      </Table.Td>
                      <Table.Td ta="right">
                        <Money value={sc.commission_per_lot} tone="none" />
                      </Table.Td>
                      <Table.Td ta="right">{sc.trades}</Table.Td>
                      <Table.Td ta="right">
                        {sc.win_rate_pct.toFixed(1)}%
                      </Table.Td>
                      <Table.Td
                        ta="right"
                        c={sc.net_return_pct >= 0 ? "teal" : "red"}
                        fw={600}
                      >
                        {sc.net_return_pct >= 0 ? "+" : ""}
                        {sc.net_return_pct.toFixed(2)}%
                      </Table.Td>
                      <Table.Td ta="right">
                        {sc.expectancy_r.toFixed(3)}R
                      </Table.Td>
                      <Table.Td ta="right">
                        {sc.max_drawdown_pct.toFixed(2)}%
                      </Table.Td>
                      <Table.Td ta="right">
                        {sc.profit_factor !== null
                          ? sc.profit_factor.toFixed(2)
                          : "—"}
                      </Table.Td>
                      <Table.Td ta="center">
                        <Badge
                          color={sc.survives ? "teal" : "red"}
                          variant="light"
                          leftSection={
                            sc.survives ? (
                              <IconCheck size={12} />
                            ) : (
                              <IconX size={12} />
                            )
                          }
                        >
                          {sc.survives ? "Survives" : "Fails"}
                        </Badge>
                      </Table.Td>
                    </Table.Tr>
                  ))}
                </Table.Tbody>
              </Table>
            </Table.ScrollContainer>
          </Stack>
        </Card>
      )}

      {data?.monte_carlo && (
        <Card withBorder radius="md" p="md">
          <Stack gap="sm">
            <Group justify="space-between" wrap="wrap">
              <Title order={4}>Monte Carlo drawdown</Title>
              <Badge variant="light" color="indigo">
                {data.monte_carlo.iterations} shuffles ·{" "}
                {data.monte_carlo.trades} trades
              </Badge>
            </Group>
            <Text size="xs" c="dimmed">
              Shuffles the realised baseline trade order deterministically to
              show how bad the drawdown could get from an unlucky streak alone.
            </Text>
            <SimpleGrid cols={{ base: 1, sm: 3 }} spacing="md">
              <Card withBorder radius="sm" p="sm">
                <Text size="xs" c="dimmed">
                  Median max drawdown
                </Text>
                <Text size="xl" fw={700} data-testid="mc-median">
                  {data.monte_carlo.median_max_drawdown_pct.toFixed(2)}%
                </Text>
              </Card>
              <Card withBorder radius="sm" p="sm">
                <Text size="xs" c="dimmed">
                  95th percentile max drawdown
                </Text>
                <Text size="xl" fw={700} c="orange" data-testid="mc-p95">
                  {data.monte_carlo.p95_max_drawdown_pct.toFixed(2)}%
                </Text>
              </Card>
              <Card withBorder radius="sm" p="sm">
                <Text size="xs" c="dimmed">
                  Worst simulated drawdown
                </Text>
                <Text size="xl" fw={700} c="red" data-testid="mc-worst">
                  {data.monte_carlo.worst_max_drawdown_pct.toFixed(2)}%
                </Text>
              </Card>
            </SimpleGrid>
          </Stack>
        </Card>
      )}

      {data?.regimes && data.regimes.length > 0 && (
        <Card withBorder radius="md" p="md">
          <Stack gap="xs">
            <Title order={4}>Regime breakdown</Title>
            <Text size="xs" c="dimmed">
              Groups baseline trades by market condition at signal close (no
              lookahead). Use this to see where the strategy actually earns its
              edge.
            </Text>
            <Tabs defaultValue="trend" keepMounted={false}>
              <Tabs.List>
                <Tabs.Tab value="trend">Trend (ADX)</Tabs.Tab>
                <Tabs.Tab value="volatility">Volatility (ATR)</Tabs.Tab>
                <Tabs.Tab value="session">Session (UTC)</Tabs.Tab>
              </Tabs.List>
              {(["trend", "volatility", "session"] as const).map((dim) => {
                const rows = (data.regimes ?? []).filter(
                  (r) => r.dimension === dim,
                );
                return (
                  <Tabs.Panel key={dim} value={dim} pt="xs">
                    <Table.ScrollContainer minWidth={520}>
                      <Table striped highlightOnHover verticalSpacing="xs">
                        <Table.Thead>
                          <Table.Tr>
                            <Table.Th>Regime</Table.Th>
                            <Table.Th ta="right">Trades</Table.Th>
                            <Table.Th ta="right">Win rate</Table.Th>
                            <Table.Th ta="right">Net P&amp;L</Table.Th>
                            <Table.Th ta="right">Avg R</Table.Th>
                            <Table.Th ta="right">Profit factor</Table.Th>
                          </Table.Tr>
                        </Table.Thead>
                        <Table.Tbody>
                          {rows.map((r) => (
                            <Table.Tr key={`${r.dimension}:${r.bucket}`}>
                              <Table.Td fw={500}>{r.label}</Table.Td>
                              <Table.Td ta="right">{r.trades}</Table.Td>
                              <Table.Td ta="right">
                                {r.win_rate_pct.toFixed(1)}%
                              </Table.Td>
                              <Table.Td
                                ta="right"
                                c={
                                  r.net_pnl > 0
                                    ? "teal"
                                    : r.net_pnl < 0
                                      ? "red"
                                      : undefined
                                }
                                fw={600}
                              >
                                <Money value={r.net_pnl} signed />
                              </Table.Td>
                              <Table.Td ta="right">
                                {r.average_r.toFixed(3)}R
                              </Table.Td>
                              <Table.Td ta="right">
                                {r.profit_factor !== null
                                  ? r.profit_factor.toFixed(2)
                                  : "—"}
                              </Table.Td>
                            </Table.Tr>
                          ))}
                        </Table.Tbody>
                      </Table>
                    </Table.ScrollContainer>
                  </Tabs.Panel>
                );
              })}
            </Tabs>
          </Stack>
        </Card>
      )}
    </Stack>
  );
}
