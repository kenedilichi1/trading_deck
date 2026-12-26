import {
  Badge,
  Card,
  Divider,
  Group,
  Paper,
  SimpleGrid,
  Stack,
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
import type { ReportDetail } from "@/api/types";
import { HelpTip } from "@/components/HelpTip";
import { MoneyChart } from "@/components/MoneyChart";
import { Empty } from "@/components/States";
import {
  GLOSSARY,
  describeReportTrade,
  pairLabel,
  plainReason,
  spanWords,
  strategyMeta,
} from "@/lib/plainEnglish";
import { formatDollars, formatPct } from "@/lib/riskMath";
import { bestWorstDays } from "./helpers";

export function ReportView({ detail }: { detail: ReportDetail }) {
  const m = detail.metrics;
  const points = detail.equity_daily.map((p) => ({
    time: p.time,
    equity: p.equity,
  }));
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
      <Paper
        withBorder
        p="lg"
        radius="md"
        bg="var(--mantine-color-default-hover)"
      >
        <Stack gap="xs">
          <Group justify="space-between" wrap="wrap" gap="xs">
            <Group gap="xs">
              <Title order={3}>{strategyMeta(detail.strategy).title}</Title>
              <Badge variant="light">{pairLabel(detail.pair)}</Badge>
            </Group>
            <Badge
              variant="light"
              color={
                detail.beats_baseline === true
                  ? "teal"
                  : detail.beats_baseline === false
                    ? "red"
                    : "gray"
              }
            >
              Better than doing nothing: {better}
            </Badge>
          </Group>
          <Text size="lg">
            Over {period}:{" "}
            <strong>
              {m.trades} {m.trades === 1 ? "trade" : "trades"},{" "}
              <span className={pnlTone}>
                {formatDollars(m.net_pnl, { signed: true, exact: true })}
              </span>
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
              Note: {detail.missing_trade_days_count} trading days in the
              requested range had no saved price data.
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
              This strategy did not place any trades during this test window.
              Try a longer date range on Strategies.
            </Empty>
          ) : (
            <Card>
              <Stack gap="xs">
                {detail.trades.map((trade, idx) => (
                  <Stack key={idx} gap={4}>
                    {idx > 0 && <Divider />}
                    <Text size="sm">
                      {describeReportTrade(trade, detail.pair)}
                    </Text>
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
                <Text size="xs" c="dimmed">
                  Net profit / loss
                </Text>
                <Text fw={600}>
                  {formatDollars(m.net_pnl, { signed: true, exact: true })}
                </Text>
              </Stack>
              <Stack gap={2}>
                <Text size="xs" c="dimmed">
                  Return
                </Text>
                <Text fw={600}>{formatPct(m.return_pct)}</Text>
              </Stack>
              <Stack gap={2}>
                <Group gap={4}>
                  <Text size="xs" c="dimmed">
                    Worst drop
                  </Text>
                  <HelpTip text={GLOSSARY.drawdown} />
                </Group>
                <Text fw={600}>{formatPct(m.max_drawdown_pct)}</Text>
              </Stack>
              <Stack gap={2}>
                <Group gap={4}>
                  <Text size="xs" c="dimmed">
                    Win rate
                  </Text>
                  <HelpTip text={GLOSSARY.winRate} />
                </Group>
                <Text fw={600}>{formatPct(m.win_rate_pct)}</Text>
              </Stack>
              <Stack gap={2}>
                <Group gap={4}>
                  <Text size="xs" c="dimmed">
                    Sharpe
                  </Text>
                  <HelpTip text={GLOSSARY.sharpe} />
                </Group>
                <Text fw={600}>{m.sharpe.toFixed(2)}</Text>
              </Stack>
              <Stack gap={2}>
                <Group gap={4}>
                  <Text size="xs" c="dimmed">
                    Profit factor
                  </Text>
                  <HelpTip text={GLOSSARY.profitFactor} />
                </Group>
                <Text fw={600}>
                  {m.profit_factor === null
                    ? "n/a"
                    : m.profit_factor.toFixed(2)}
                </Text>
              </Stack>
              <Stack gap={2}>
                <Text size="xs" c="dimmed">
                  Trades
                </Text>
                <Text fw={600}>{m.trades}</Text>
              </Stack>
              <Stack gap={2}>
                <Text size="xs" c="dimmed">
                  Average R
                </Text>
                <Text fw={600}>{m.average_r.toFixed(2)}</Text>
              </Stack>
            </SimpleGrid>
          </Card>
        </Tabs.Panel>
      </Tabs>
    </Stack>
  );
}
