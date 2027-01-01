import { Money } from "@/components/ui/Numbers";
import {
  Alert,
  Badge,
  Button,
  Card,
  Group,
  Stack,
  Text,
  Title,
  Tooltip,
} from "@mantine/core";
import {
  IconChartCandle,
  IconCheck,
  IconFlask,
  IconPlayerPlay,
  IconSparkles,
  IconX,
} from "@tabler/icons-react";
import type { AccountMode, StrategyEntry } from "@/types/api";
import { ConsistencyChecks } from "@/components/ConsistencyChecks";
import { runWords } from "@/utils/mode";
import { useNavigate } from "react-router-dom";
import { pairLabel, strategyMeta, timeframeWords } from "@/utils/plainEnglish";
import { strategyTradeability } from "@/utils/riskMath";

export function StrategyEntryCard({
  entry,
  balance,
  riskPct,
  leverageSet,
  canRun,
  mode,
  onTest,
  onReplay,
}: {
  entry: StrategyEntry;
  balance: number;
  riskPct: number | null;
  leverageSet: boolean;
  canRun: boolean;
  mode: AccountMode;
  onTest: () => void;
  onReplay: () => void;
}) {
  const navigate = useNavigate();
  const meta = strategyMeta(entry.name);
  const tradeability = strategyTradeability(
    balance,
    riskPct,
    leverageSet,
    meta.stopPips,
  );
  const latest = entry.latest_backtest;
  const badgeColor =
    tradeability.status === "ready"
      ? "teal"
      : tradeability.status === "tight"
        ? "yellow"
        : "red";

  return (
    <Card aria-label={entry.name ?? entry.path}>
      <Stack gap="sm" h="100%" justify="space-between">
        <Stack gap="xs">
          <Group justify="space-between" align="flex-start" wrap="nowrap">
            <Stack gap={2}>
              <Group gap="xs">
                <Title order={4}>{meta.title}</Title>
                {meta.recommended && (
                  <Badge
                    size="xs"
                    variant="light"
                    color="indigo"
                    leftSection={<IconSparkles size={10} />}
                  >
                    Starter pick
                  </Badge>
                )}
              </Group>
              <Text size="xs" c="dimmed">
                {entry.pairs.map(pairLabel).join(", ")} ·{" "}
                {timeframeWords(entry.timeframe)}
              </Text>
            </Stack>
            <Badge
              size="xs"
              variant="light"
              color={entry.ok ? "teal" : "red"}
              leftSection={
                entry.ok ? <IconCheck size={11} /> : <IconX size={11} />
              }
            >
              {entry.ok ? "Ready" : "Needs fix"}
            </Badge>
          </Group>

          <Text size="sm">{meta.idea}</Text>

          {!entry.ok && entry.errors.length > 0 && (
            <Alert color="red" variant="light" p="xs">
              <Text size="xs">{entry.errors[0]}</Text>
            </Alert>
          )}

          {entry.checks_stale && entry.checks.length > 0 && (
            <Text size="xs" c="dimmed">
              These checks are from an older version of this strategy. Validate it again to refresh them.
            </Text>
          )}
          <ConsistencyChecks checks={entry.checks} />

          <Group gap="xs" wrap="wrap">
            <Tooltip
              label={tradeability.explanation}
              multiline
              w={260}
              withArrow
            >
              <Badge size="sm" variant="dot" color={badgeColor}>
                {tradeability.label}
              </Badge>
            </Tooltip>
            <Text size="xs" c="dimmed">
              Typical stop: {meta.stopPips[0]}–{meta.stopPips[1]} pips
            </Text>
          </Group>

          <Card
            p="xs"
            radius="sm"
            bg="var(--mantine-color-default-hover)"
            withBorder={false}
          >
            {latest ? (
              <Group justify="space-between" wrap="wrap" gap="xs">
                <Text size="xs" c="dimmed">
                  Last test ({pairLabel(latest.pair)}):
                </Text>
                <Text size="xs" fw={600}>
                  <Money value={latest.metrics.net_pnl} signed /> ·{" "}
                  {latest.metrics.trades}{" "}
                  {latest.metrics.trades === 1 ? "trade" : "trades"}
                </Text>
              </Group>
            ) : (
              <Text size="xs" c="dimmed">
                Not tested yet — run a history test to see how it performs.
              </Text>
            )}
          </Card>
        </Stack>

        <Stack gap="xs">
          <Group grow wrap="wrap">
            <Button
              miw="max-content"
              variant="filled"
              disabled={!canRun}
              leftSection={<IconFlask size={16} />}
              onClick={() => {
                onTest();
              }}
            >
              Test on history
            </Button>
            <Button
              miw="max-content"
              variant="light"
              disabled={!canRun}
              leftSection={<IconPlayerPlay size={16} />}
              onClick={() => {
                onReplay();
              }}
            >
              {runWords(mode).title}
            </Button>
          </Group>
          {entry.name && (
            <Group grow wrap="wrap">
              <Button
                variant="subtle"
                size="xs"
                leftSection={<IconChartCandle size={14} />}
                onClick={() => {
                  const params = new URLSearchParams({
                    strategy: entry.name ?? "",
                    symbol: entry.pairs[0] ?? "EURUSD",
                    ...(entry.timeframe ? { timeframe: entry.timeframe } : {}),
                  });
                  void navigate(`/charts?${params.toString()}`);
                }}
              >
                View chart
              </Button>
              <Button
                variant="subtle"
                size="xs"
                leftSection={<IconFlask size={14} />}
                onClick={() => {
                  const params = new URLSearchParams({
                    strategy: entry.name ?? "",
                    symbol: entry.pairs[0] ?? "EURUSD",
                  });
                  void navigate(`/research?${params.toString()}`);
                }}
              >
                Stress test
              </Button>
            </Group>
          )}
        </Stack>
      </Stack>
    </Card>
  );
}
