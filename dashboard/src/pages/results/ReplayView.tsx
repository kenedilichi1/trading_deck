import {
  Badge,
  Button,
  Card,
  Divider,
  Group,
  Paper,
  SegmentedControl,
  Stack,
  Table,
  Tabs,
  Text,
  Title,
} from "@mantine/core";
import {
  IconChartLine,
  IconInfoCircle,
  IconListCheck,
  IconListDetails,
} from "@tabler/icons-react";
import { useState } from "react";
import { useOutletContext } from "react-router-dom";
import { api } from "@/api/client";
import type { Outcome, RunInfo } from "@/api/types";
import { runWords } from "@/lib/mode";
import { DecisionCard } from "./DecisionCard";
import { MoneyChart } from "@/components/MoneyChart";
import type { ShellContext } from "@/components/Shell";
import { Empty, Loaded } from "@/components/States";
import {
  describeTrade,
  pairLabel,
  shortDateTime,
  spanWords,
} from "@/lib/plainEnglish";
import { formatDollars } from "@/lib/riskMath";
import { useApi } from "@/lib/useApi";
import { bestWorstDays } from "./helpers";
import { ReplayTradeChart } from "./ReplayTradeChart";

export function ReplayView({ runInfo }: { runInfo: RunInfo }) {
  const { mode } = useOutletContext<ShellContext>();
  const equityApi = useApi(
    () => api.equity(runInfo.id),
    `res-eq:${runInfo.id}`,
  );
  const tradesApi = useApi(
    () => api.trades(runInfo.id),
    `res-tr:${runInfo.id}`,
  );
  const [outcomeFilter, setOutcomeFilter] = useState<string>("all");
  const decisionsApi = useApi(
    () =>
      api.decisions(runInfo.id, {
        outcome:
          outcomeFilter === "all" ? undefined : (outcomeFilter as Outcome),
        limit: 50,
      }),
    `res-dec:${runInfo.id}:${outcomeFilter}`,
  );
  const [selectedTradeId, setSelectedTradeId] = useState<string | null>(null);

  const equityPoints =
    equityApi.state.status === "ready"
      ? equityApi.state.data.points.map((p) => ({
          time: p.time,
          equity: Number(p.equity),
        }))
      : [];
  const tradeList =
    tradesApi.state.status === "ready" ? tradesApi.state.data.trades : [];
  const totalPnl = tradeList.reduce((acc, t) => acc + Number(t.pnl), 0);
  const { best, worst } = bestWorstDays(equityPoints);
  const selectedTrade =
    tradeList.find((t) => t.position_id === selectedTradeId) ??
    tradeList[0] ??
    null;

  return (
    <Stack gap="lg">
      <Paper
        withBorder
        p="lg"
        radius="md"
        bg="var(--mantine-color-default-hover)"
      >
        <Stack gap="xs">
          <Group justify="space-between" wrap="wrap" gap="xs">
            <Group gap="xs">
              <Title order={3}>{runInfo.label}</Title>
              <Badge variant="light" color="indigo">
                {runInfo.kind === "replay" ? runWords(mode).title : "Live desk"}
              </Badge>
            </Group>
          </Group>
          <Text size="lg">
            Over {spanWords(runInfo.first_time, runInfo.last_time)}:{" "}
            <strong>
              {tradeList.length} {tradeList.length === 1 ? "trade" : "trades"},{" "}
              <span
                className={totalPnl > 0 ? "gain" : totalPnl < 0 ? "loss" : ""}
              >
                {formatDollars(totalPnl, { signed: true, exact: true })}
              </span>
            </strong>
            {best !== null && worst !== null && (
              <>
                . Best mark{" "}
                <strong className={best > 0 ? "gain" : ""}>
                  {formatDollars(best, { signed: true, exact: true })}
                </strong>
                , worst mark{" "}
                <strong className={worst < 0 ? "loss" : ""}>
                  {formatDollars(worst, { signed: true, exact: true })}
                </strong>
              </>
            )}
            .
          </Text>
        </Stack>
      </Paper>

      <Tabs defaultValue="summary">
        <Tabs.List mb="md">
          <Tabs.Tab value="summary" leftSection={<IconChartLine size={15} />}>
            Summary
          </Tabs.Tab>
          <Tabs.Tab value="trades" leftSection={<IconListDetails size={15} />}>
            Trades ({tradeList.length})
          </Tabs.Tab>
          <Tabs.Tab value="decisions" leftSection={<IconListCheck size={15} />}>
            Decisions
          </Tabs.Tab>
          <Tabs.Tab value="details" leftSection={<IconInfoCircle size={15} />}>
            Details
          </Tabs.Tab>
        </Tabs.List>

        <Tabs.Panel value="summary">
          <Card>
            <Stack gap="sm">
              <Title order={4}>Money over time</Title>
              {equityPoints.length === 0 ? (
                <Empty>No equity marks recorded yet for this run.</Empty>
              ) : (
                <MoneyChart points={equityPoints} />
              )}
            </Stack>
          </Card>
        </Tabs.Panel>

        <Tabs.Panel value="trades">
          <Loaded state={tradesApi.state}>
            {({ trades }) =>
              trades.length === 0 ? (
                <Empty>No closed trades in this run yet.</Empty>
              ) : (
                <Stack gap="md">
                  <Card>
                    <Stack gap="xs">
                      {trades.map((t, idx) => (
                        <Stack key={t.position_id} gap={4}>
                          {idx > 0 && <Divider />}
                          <Group justify="space-between" wrap="wrap" gap="xs">
                            <Text
                              size="sm"
                              fw={
                                selectedTrade?.position_id === t.position_id
                                  ? 600
                                  : 400
                              }
                            >
                              {describeTrade(t)}
                            </Text>
                            <Button
                              size="compact-xs"
                              variant={
                                selectedTrade?.position_id === t.position_id
                                  ? "filled"
                                  : "light"
                              }
                              onClick={() => {
                                setSelectedTradeId(t.position_id);
                              }}
                            >
                              Show on chart
                            </Button>
                          </Group>
                        </Stack>
                      ))}
                    </Stack>
                  </Card>

                  {selectedTrade && (
                    <Card>
                      <Stack gap="sm">
                        <Title order={4}>
                          Price chart: {pairLabel(selectedTrade.symbol)} (
                          {selectedTrade.side})
                        </Title>
                        <ReplayTradeChart
                          run={runInfo.id}
                          trade={selectedTrade}
                        />
                      </Stack>
                    </Card>
                  )}
                </Stack>
              )
            }
          </Loaded>
        </Tabs.Panel>

        <Tabs.Panel value="decisions">
          <Stack gap="md">
            <SegmentedControl
              value={outcomeFilter}
              onChange={setOutcomeFilter}
              data={[
                { label: "All", value: "all" },
                { label: "Taken", value: "taken" },
                { label: "Skipped", value: "skipped_by_desk" },
                { label: "Blocked", value: "blocked_by_risk" },
              ]}
            />
            <Loaded state={decisionsApi.state}>
              {(page) =>
                page.items.length === 0 ? (
                  <Empty>No decisions match this filter yet.</Empty>
                ) : (
                  <Stack gap="md">
                    {page.items.map((d) => (
                      <DecisionCard key={d.id} decision={d} run={runInfo.id} />
                    ))}
                  </Stack>
                )
              }
            </Loaded>
          </Stack>
        </Tabs.Panel>

        <Tabs.Panel value="details">
          <Card>
            <Table withTableBorder>
              <Table.Tbody>
                <Table.Tr>
                  <Table.Td fw={500}>Run ID</Table.Td>
                  <Table.Td>{runInfo.id}</Table.Td>
                </Table.Tr>
                <Table.Tr>
                  <Table.Td fw={500}>Started</Table.Td>
                  <Table.Td>{shortDateTime(runInfo.first_time)}</Table.Td>
                </Table.Tr>
                <Table.Tr>
                  <Table.Td fw={500}>Last updated</Table.Td>
                  <Table.Td>{shortDateTime(runInfo.last_time)}</Table.Td>
                </Table.Tr>
                <Table.Tr>
                  <Table.Td fw={500}>Closed trades</Table.Td>
                  <Table.Td>{runInfo.trades}</Table.Td>
                </Table.Tr>
              </Table.Tbody>
            </Table>
          </Card>
        </Tabs.Panel>
      </Tabs>
    </Stack>
  );
}
