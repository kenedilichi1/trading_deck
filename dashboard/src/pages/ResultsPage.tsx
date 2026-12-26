import {
  Alert,
  Badge,
  Button,
  Card,
  Divider,
  Group,
  Paper,
  Progress,
  SegmentedControl,
  Select,
  SimpleGrid,
  Stack,
  Table,
  Tabs,
  Text,
  Title,
} from "@mantine/core";
import {
  IconActivity,
  IconChartLine,
  IconInfoCircle,
  IconListCheck,
  IconListDetails,
  IconX,
} from "@tabler/icons-react";
import { useMemo, useState } from "react";
import { useNavigate, useOutletContext, useSearchParams } from "react-router-dom";
import { api } from "../api/client";
import type { Job, Outcome, ReportDetail, ReportSummary, RunInfo, TradeView } from "../api/types";
import { isJobActive, jobName } from "../components/ActivityMonitor";
import { runWords } from "../lib/mode";
import { CandleChart, type ChartLine, type ChartMarker } from "../components/CandleChart";
import { HelpTip } from "../components/HelpTip";
import { MoneyChart } from "../components/MoneyChart";
import type { ShellContext } from "../components/Shell";
import { Empty, Loaded } from "../components/States";
import {
  GLOSSARY,
  describeReportTrade,
  describeTrade,
  outcomeLabel,
  pairLabel,
  plainJobError,
  plainReason,
  reportIdFromPath,
  shortDateTime,
  spanWords,
  strategyMeta,
} from "../lib/plainEnglish";
import { formatDollars, formatPct } from "../lib/riskMath";
import { useSession } from "../lib/session";
import { barSpanMs } from "../lib/timeframes";
import { useApi } from "../lib/useApi";

function bestWorstDays(points: { time: string; equity: number }[]): {
  best: number | null;
  worst: number | null;
} {
  if (points.length < 2) return { best: null, worst: null };
  let best = Number.NEGATIVE_INFINITY;
  let worst = Number.POSITIVE_INFINITY;
  for (let i = 1; i < points.length; i++) {
    const prev = points[i - 1];
    const curr = points[i];
    if (!prev || !curr) continue;
    const delta = curr.equity - prev.equity;
    if (delta > best) best = delta;
    if (delta < worst) worst = delta;
  }
  return {
    best: Number.isFinite(best) ? best : null,
    worst: Number.isFinite(worst) ? worst : null,
  };
}

function ReplayTradeChart({ run, trade }: { run: string; trade: TradeView }) {
  const decision = useApi(() => api.decision(run, trade.decision_id), `trade-dec:${run}:${trade.decision_id}`);
  return (
    <Loaded state={decision.state}>
      {(d) => <ReplayTradeBars run={run} trade={trade} timeframe={d.signal.timeframe} />}
    </Loaded>
  );
}

function ReplayTradeBars({ run, trade, timeframe }: { run: string; trade: TradeView; timeframe: string }) {
  const range = useMemo(
    () => ({
      start: new Date(Date.parse(trade.entry_time) - barSpanMs(timeframe, 30)).toISOString(),
      end: new Date(Date.parse(trade.exit_time) + barSpanMs(timeframe, 30)).toISOString(),
    }),
    [trade, timeframe],
  );
  const bars = useApi(
    () => api.bars(run, { symbol: trade.symbol, timeframe, ...range }),
    `trade-bars:${run}:${trade.position_id}:${timeframe}`,
  );
  const markers = useMemo<ChartMarker[]>(() => {
    const buy = trade.side === "buy";
    return [
      {
        time: trade.entry_time,
        position: buy ? "belowBar" : "aboveBar",
        shape: buy ? "arrowUp" : "arrowDown",
        color: "#4c6ef5",
        text: `entry ${trade.side}`,
      },
      {
        time: trade.exit_time,
        position: buy ? "aboveBar" : "belowBar",
        shape: "circle",
        color: Number(trade.pnl) >= 0 ? "#12b886" : "#fa5252",
        text: `exit ${formatDollars(Number(trade.pnl), { signed: true, exact: true })}`,
      },
    ];
  }, [trade]);
  const lines = useMemo<ChartLine[]>(
    () => (trade.stop_price === null ? [] : [{ price: trade.stop_price, title: "stop", color: "#fa5252" }]),
    [trade],
  );
  return (
    <Loaded state={bars.state}>
      {(view) =>
        view.bars.length === 0 ? (
          <Empty>No price bars stored for this trade&apos;s time window.</Empty>
        ) : (
          <CandleChart bars={view.bars} markers={markers} lines={lines} label="Trade price chart" />
        )
      }
    </Loaded>
  );
}

function jobSummaryText(job: Job): string | null {
  if (job.result?.kind === "backtest") {
    const first = job.result.runs[0];
    if (!first) return null;
    const pnl = formatDollars(first.metrics.net_pnl, { signed: true, exact: true });
    const count = first.metrics.trades;
    return `${strategyMeta(first.strategy).title} · ${pairLabel(first.pair)} · ${pnl} (${count} ${count === 1 ? "trade" : "trades"})`;
  }
  if (job.result?.kind === "replay") {
    const r = job.result;
    const pnl = formatDollars(Number(r.net_pnl), { signed: true, exact: true });
    return `${strategyMeta(r.strategy).title} · ${pairLabel(r.pair)} · ${pnl} (${r.trades} ${r.trades === 1 ? "trade" : "trades"})`;
  }
  if (job.result?.kind === "data_fetch") {
    const r = job.result;
    return `${pairLabel(r.symbol)} · ${r.fetched.length} days downloaded`;
  }
  if (job.result?.kind === "intelligence_refresh") {
    const r = job.result;
    const parts = [
      `${r.news_saved} headlines`,
      `${r.rates_saved} rates`,
      `${r.cot_saved} COT`,
    ];
    if (r.errors.length > 0) parts.push(`${r.errors.length} feed errors`);
    return parts.join(" · ");
  }
  return null;
}

function ActivityTab() {
  const navigate = useNavigate();
  const { mode } = useOutletContext<ShellContext>();
  const { active: hasSession } = useSession();
  const { state, reload } = useApi(
    () => api.jobs(30),
    "results-activity",
    (jobs) => (jobs.some(isJobActive) ? 2000 : null),
  );

  const cancel = async (id: string) => {
    try {
      await api.cancelJob(id);
      reload();
    } catch {
      // handled visually on next refresh
    }
  };

  return (
    <Loaded state={state}>
      {(jobs: Job[]) =>
        jobs.length === 0 ? (
          <Empty
            title="No background tasks yet"
            actionLabel="Go to Strategies"
            onAction={() => {
              void navigate("/strategies");
            }}
          >
            Downloads, history tests, and {runWords(mode).lowerPlural} show up here while they work and after they finish.
          </Empty>
        ) : (
          <Stack gap="sm">
            {jobs.map((job) => {
              const summary = jobSummaryText(job);
              const firstBacktest = job.result?.kind === "backtest" ? job.result.runs[0] : undefined;
              const reportId = firstBacktest ? reportIdFromPath(firstBacktest.report_json) : null;
              const friendlyError = job.error ? plainJobError(job.error) : null;

              return (
                <Card key={job.id} p="md">
                  <Stack gap="xs">
                    <Group justify="space-between" wrap="wrap" gap="xs">
                      <Stack gap={2}>
                        <Group gap="xs">
                          <Text fw={600} size="sm">
                            {jobName(job.kind, mode)}
                          </Text>
                          <Badge
                            size="xs"
                            variant="light"
                            color={
                              job.status === "done"
                                ? "teal"
                                : job.status === "failed"
                                  ? "red"
                                  : isJobActive(job)
                                    ? "indigo"
                                    : "gray"
                            }
                          >
                            {job.status === "done"
                              ? "Finished"
                              : job.status === "failed"
                                ? "Error"
                                : isJobActive(job)
                                  ? "Running"
                                  : job.status}
                          </Badge>
                        </Group>
                        {summary && (
                          <Text size="xs" c="dimmed">
                            {summary}
                          </Text>
                        )}
                      </Stack>
                      <Group gap="xs">
                        <Text size="xs" c="dimmed">
                          {shortDateTime(job.created_at)}
                        </Text>
                        {isJobActive(job) && (
                          <Button
                            size="compact-xs"
                            variant="subtle"
                            color="red"
                            leftSection={<IconX size={12} />}
                            disabled={!hasSession || job.cancel_requested}
                            onClick={() => {
                              void cancel(job.id);
                            }}
                          >
                            Stop
                          </Button>
                        )}
                        {reportId && (
                          <Button
                            size="compact-xs"
                            variant="light"
                            onClick={() => {
                              void navigate(`/results?source=report&report=${encodeURIComponent(reportId)}`);
                            }}
                          >
                            Open result
                          </Button>
                        )}
                        {job.result?.kind === "replay" && (
                          <Button
                            size="compact-xs"
                            variant="light"
                            onClick={() => {
                              void navigate(`/results?source=run&run=${encodeURIComponent(job.result?.kind === "replay" ? job.result.run_id : "")}`);
                            }}
                          >
                            Open result
                          </Button>
                        )}
                      </Group>
                    </Group>
                    {isJobActive(job) && (
                      <Progress
                        value={job.progress !== null && job.progress !== undefined ? job.progress * 100 : 100}
                        animated={job.progress === null || job.progress === undefined}
                        size="sm"
                      />
                    )}
                    {friendlyError && (
                      <Alert color="red" variant="light" p="xs">
                        <Group justify="space-between" align="center" wrap="wrap" gap="xs">
                          <Stack gap={2}>
                            <Text size="xs" fw={500}>
                              {friendlyError.message}
                            </Text>
                            {friendlyError.whatToDo && (
                              <Text size="xs" c="dimmed">
                                What to do: {friendlyError.whatToDo}
                              </Text>
                            )}
                          </Stack>
                          {friendlyError.actionLabel && friendlyError.actionTo && (
                            <Button
                              size="compact-xs"
                              variant="light"
                              color="red"
                              onClick={() => {
                                if (friendlyError.actionTo) void navigate(friendlyError.actionTo);
                              }}
                            >
                              {friendlyError.actionLabel}
                            </Button>
                          )}
                        </Group>
                      </Alert>
                    )}
                  </Stack>
                </Card>
              );
            })}
          </Stack>
        )
      }
    </Loaded>
  );
}

function ReportView({ detail }: { detail: ReportDetail }) {
  const m = detail.metrics;
  const points = detail.equity_daily.map((p) => ({ time: p.time, equity: p.equity }));
  const { best, worst } = bestWorstDays(points);
  const period = spanWords(detail.first_bar, detail.last_bar);
  const better =
    detail.beats_baseline === true
      ? "Yes"
      : detail.beats_baseline === false
        ? "No"
        : "Not compared yet";
  const pnlTone = m.net_pnl > 0 ? "gain" : m.net_pnl < 0 ? "loss" : "";

  return (
    <Stack gap="lg">
      <Paper withBorder p="lg" radius="md" bg="var(--mantine-color-default-hover)">
        <Stack gap="xs">
          <Group justify="space-between" wrap="wrap" gap="xs">
            <Group gap="xs">
              <Title order={3}>{strategyMeta(detail.strategy).title}</Title>
              <Badge variant="light">{pairLabel(detail.pair)}</Badge>
            </Group>
            <Badge
              variant="light"
              color={detail.beats_baseline === true ? "teal" : detail.beats_baseline === false ? "red" : "gray"}
            >
              Better than doing nothing: {better}
            </Badge>
          </Group>
          <Text size="lg">
            Over {period}:{" "}
            <strong>
              {m.trades} {m.trades === 1 ? "trade" : "trades"},{" "}
              <span className={pnlTone}>{formatDollars(m.net_pnl, { signed: true, exact: true })}</span>
            </strong>
            {best !== null && worst !== null && (
              <>
                . Best day{" "}
                <strong className={best > 0 ? "gain" : ""}>
                  {formatDollars(best, { signed: true, exact: true })}
                </strong>
                , worst day{" "}
                <strong className={worst < 0 ? "loss" : ""}>
                  {formatDollars(worst, { signed: true, exact: true })}
                </strong>
              </>
            )}
            .
          </Text>
          {detail.missing_trade_days_count > 0 && (
            <Text size="xs" c="dimmed">
              Note: {detail.missing_trade_days_count} trading days in the requested range had no saved price data.
            </Text>
          )}
        </Stack>
      </Paper>

      <Tabs defaultValue="summary">
        <Tabs.List mb="md">
          <Tabs.Tab value="summary" leftSection={<IconChartLine size={15} />}>
            Summary
          </Tabs.Tab>
          <Tabs.Tab value="trades" leftSection={<IconListDetails size={15} />}>
            Trades ({detail.trades.length})
          </Tabs.Tab>
          <Tabs.Tab value="decisions" leftSection={<IconListCheck size={15} />}>
            Skipped ({Object.values(detail.skipped).reduce((a, b) => a + b, 0)})
          </Tabs.Tab>
          <Tabs.Tab value="details" leftSection={<IconInfoCircle size={15} />}>
            Details
          </Tabs.Tab>
        </Tabs.List>

        <Tabs.Panel value="summary">
          <Card>
            <Stack gap="sm">
              <Title order={4}>Money over time</Title>
              {points.length === 0 ? (
                <Empty>No equity history was saved for this test.</Empty>
              ) : (
                <MoneyChart points={points} />
              )}
            </Stack>
          </Card>
        </Tabs.Panel>

        <Tabs.Panel value="trades">
          {detail.trades.length === 0 ? (
            <Empty title="No trades taken">
              This strategy did not place any trades during this test window. Try a longer date
              range on Strategies.
            </Empty>
          ) : (
            <Card>
              <Stack gap="xs">
                {detail.trades.map((trade, idx) => (
                  <Stack key={idx} gap={4}>
                    {idx > 0 && <Divider />}
                    <Text size="sm">{describeReportTrade(trade, detail.pair)}</Text>
                  </Stack>
                ))}
              </Stack>
            </Card>
          )}
        </Tabs.Panel>

        <Tabs.Panel value="decisions">
          {Object.keys(detail.skipped).length === 0 ? (
            <Empty>No signals were skipped during this test.</Empty>
          ) : (
            <Card>
              <Stack gap="xs">
                {Object.entries(detail.skipped).map(([reason, count]) => (
                  <Group key={reason} justify="space-between">
                    <Text size="sm">{plainReason(reason)}</Text>
                    <Badge variant="light">{count} skipped</Badge>
                  </Group>
                ))}
              </Stack>
            </Card>
          )}
        </Tabs.Panel>

        <Tabs.Panel value="details">
          <Card>
            <SimpleGrid cols={{ base: 2, sm: 4 }} spacing="md">
              <Stack gap={2}>
                <Text size="xs" c="dimmed">Net profit / loss</Text>
                <Text fw={600}>{formatDollars(m.net_pnl, { signed: true, exact: true })}</Text>
              </Stack>
              <Stack gap={2}>
                <Text size="xs" c="dimmed">Return</Text>
                <Text fw={600}>{formatPct(m.return_pct)}</Text>
              </Stack>
              <Stack gap={2}>
                <Group gap={4}>
                  <Text size="xs" c="dimmed">Worst drop</Text>
                  <HelpTip text={GLOSSARY.drawdown} />
                </Group>
                <Text fw={600}>{formatPct(m.max_drawdown_pct)}</Text>
              </Stack>
              <Stack gap={2}>
                <Group gap={4}>
                  <Text size="xs" c="dimmed">Win rate</Text>
                  <HelpTip text={GLOSSARY.winRate} />
                </Group>
                <Text fw={600}>{formatPct(m.win_rate_pct)}</Text>
              </Stack>
              <Stack gap={2}>
                <Group gap={4}>
                  <Text size="xs" c="dimmed">Sharpe</Text>
                  <HelpTip text={GLOSSARY.sharpe} />
                </Group>
                <Text fw={600}>{m.sharpe.toFixed(2)}</Text>
              </Stack>
              <Stack gap={2}>
                <Group gap={4}>
                  <Text size="xs" c="dimmed">Profit factor</Text>
                  <HelpTip text={GLOSSARY.profitFactor} />
                </Group>
                <Text fw={600}>{m.profit_factor === null ? "n/a" : m.profit_factor.toFixed(2)}</Text>
              </Stack>
              <Stack gap={2}>
                <Text size="xs" c="dimmed">Trades</Text>
                <Text fw={600}>{m.trades}</Text>
              </Stack>
              <Stack gap={2}>
                <Text size="xs" c="dimmed">Average R</Text>
                <Text fw={600}>{m.average_r.toFixed(2)}</Text>
              </Stack>
            </SimpleGrid>
          </Card>
        </Tabs.Panel>
      </Tabs>
    </Stack>
  );
}

function ReplayView({ runInfo }: { runInfo: RunInfo }) {
  const { mode } = useOutletContext<ShellContext>();
  const equityApi = useApi(() => api.equity(runInfo.id), `res-eq:${runInfo.id}`);
  const tradesApi = useApi(() => api.trades(runInfo.id), `res-tr:${runInfo.id}`);
  const [outcomeFilter, setOutcomeFilter] = useState<string>("all");
  const decisionsApi = useApi(
    () =>
      api.decisions(runInfo.id, {
        outcome: outcomeFilter === "all" ? undefined : (outcomeFilter as Outcome),
        limit: 50,
      }),
    `res-dec:${runInfo.id}:${outcomeFilter}`,
  );
  const [selectedTradeId, setSelectedTradeId] = useState<string | null>(null);

  const equityPoints =
    equityApi.state.status === "ready"
      ? equityApi.state.data.points.map((p) => ({ time: p.time, equity: Number(p.equity) }))
      : [];
  const tradeList = tradesApi.state.status === "ready" ? tradesApi.state.data.trades : [];
  const totalPnl = tradeList.reduce((acc, t) => acc + Number(t.pnl), 0);
  const { best, worst } = bestWorstDays(equityPoints);
  const selectedTrade = tradeList.find((t) => t.position_id === selectedTradeId) ?? tradeList[0] ?? null;

  return (
    <Stack gap="lg">
      <Paper withBorder p="lg" radius="md" bg="var(--mantine-color-default-hover)">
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
              <span className={totalPnl > 0 ? "gain" : totalPnl < 0 ? "loss" : ""}>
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
                            <Text size="sm" fw={selectedTrade?.position_id === t.position_id ? 600 : 400}>
                              {describeTrade(t)}
                            </Text>
                            <Button
                              size="compact-xs"
                              variant={selectedTrade?.position_id === t.position_id ? "filled" : "light"}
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
                          Price chart: {pairLabel(selectedTrade.symbol)} ({selectedTrade.side})
                        </Title>
                        <ReplayTradeChart run={runInfo.id} trade={selectedTrade} />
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
                  <Card>
                    <Stack gap="xs">
                      {page.items.map((d, idx) => (
                        <Stack key={d.id} gap={4}>
                          {idx > 0 && <Divider />}
                          <Group justify="space-between" align="flex-start" wrap="wrap" gap="xs">
                            <Stack gap={2}>
                              <Group gap="xs">
                                <Badge
                                  size="xs"
                                  variant="light"
                                  color={d.outcome === "taken" ? "teal" : d.outcome === "skipped_by_desk" ? "yellow" : "red"}
                                >
                                  {outcomeLabel(d.outcome)}
                                </Badge>
                                <Text size="sm" fw={500}>
                                  {strategyMeta(d.strategy).title} · {pairLabel(d.symbol)} {d.side}
                                </Text>
                              </Group>
                              <Text size="xs" c="dimmed">
                                {d.reasons.map(plainReason).join(" ")}
                              </Text>
                            </Stack>
                            <Text size="xs" c="dimmed">
                              {shortDateTime(d.time)}
                            </Text>
                          </Group>
                        </Stack>
                      ))}
                    </Stack>
                  </Card>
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

export function ResultsPage() {
  const navigate = useNavigate();
  const [params, setParams] = useSearchParams();
  const { runs, mode } = useOutletContext<ShellContext>();
  const words = runWords(mode);
  const reportsApi = useApi(api.reports, "results-reports");
  const reports = reportsApi.state.status === "ready" ? reportsApi.state.data : [];

  const tabParam = params.get("tab");
  const showingActivity = tabParam === "activity";
  const sourceParam = params.get("source") ?? (params.get("run") ? "run" : reports.length > 0 ? "report" : "run");
  const selectedReportId = params.get("report") ?? reports[0]?.id ?? null;
  const selectedRunId = params.get("run") ?? runs[0]?.id ?? null;

  const reportDetail = useApi(
    () => (sourceParam === "report" && selectedReportId ? api.report(selectedReportId) : Promise.resolve(null)),
    `report-detail:${sourceParam}:${selectedReportId ?? "none"}`,
  );

  const activeRun = runs.find((r) => r.id === selectedRunId) ?? null;

  return (
    <Stack gap="lg">
      <Group justify="space-between" align="flex-end" wrap="wrap" gap="md">
        <Stack gap={4}>
          <Title order={2}>Results</Title>
          <Text c="dimmed" size="sm">
            See whether each test or {words.lower} made or lost money, and why every trade happened.
          </Text>
        </Stack>

        <SegmentedControl
          value={showingActivity ? "activity" : sourceParam}
          onChange={(v) => {
            if (v === "activity") {
              setParams({ tab: "activity" });
            } else {
              setParams({ source: v });
            }
          }}
          data={[
            { label: `History tests (${reports.length})`, value: "report" },
            { label: `${words.plural} (${runs.length})`, value: "run" },
            { label: "Activity", value: "activity" },
          ]}
        />
      </Group>

      {showingActivity ? (
        <Stack gap="sm">
          <Group gap="xs">
            <IconActivity size={18} />
            <Title order={4}>Background tasks</Title>
          </Group>
          <ActivityTab />
        </Stack>
      ) : sourceParam === "report" ? (
        reports.length === 0 ? (
          <Empty
            title="No history tests yet"
            actionLabel="Test a strategy"
            onAction={() => {
              void navigate("/strategies");
            }}
          >
            Run a quick history test on any strategy to see its profit, loss, and chart here.
          </Empty>
        ) : (
          <Stack gap="md">
            <Select
              label="Choose a history test"
              maw={420}
              value={selectedReportId}
              onChange={(v) => {
                if (v) setParams({ source: "report", report: v });
              }}
              data={reports.map((r: ReportSummary) => ({
                value: r.id,
                label: `${strategyMeta(r.strategy).title} · ${pairLabel(r.pair)} · ${formatDollars(r.metrics.net_pnl, { signed: true, exact: true })} (${shortDateTime(r.generated_at).split(",")[0]})`,
              }))}
            />
            <Loaded state={reportDetail.state}>
              {(detail) => (detail ? <ReportView detail={detail} /> : <Empty>Pick a test above.</Empty>)}
            </Loaded>
          </Stack>
        )
      ) : runs.length === 0 ? (
        <Empty
          title={`No ${words.lowerPlural} yet`}
          actionLabel={`Start a ${words.lower}`}
          onAction={() => {
            void navigate("/strategies");
          }}
        >
          {words.blurb} Every trade and decision is recorded.
        </Empty>
      ) : (
        <Stack gap="md">
          <Select
            label={`Choose a ${words.lower}`}
            maw={420}
            value={selectedRunId}
            onChange={(v) => {
              if (v) setParams({ source: "run", run: v });
            }}
            data={runs.map((r) => ({
              value: r.id,
              label: `${r.label} (${r.kind === "replay" ? words.lower : "desk"}) · ${r.trades} trades`,
            }))}
          />
          {activeRun ? (
            <ReplayView runInfo={activeRun} />
          ) : (
            <Empty actionLabel="Go to Strategies" onAction={() => void navigate("/strategies")}>
              Pick a run above or start a new {words.lower}.
            </Empty>
          )}
        </Stack>
      )}
    </Stack>
  );
}
