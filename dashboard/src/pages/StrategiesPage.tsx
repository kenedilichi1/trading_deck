import { PageHeader } from "@/components/ui/Layout";
import {
  Alert,
  Badge,
  Button,
  Card,
  Group,
  Modal,
  NumberInput,
  Select,
  SimpleGrid,
  Stack,
  Text,
  TextInput,
  Title,
  Tooltip,
} from "@mantine/core";
import { notifications } from "@mantine/notifications";
import {
  IconChartCandle,
  IconCheck,
  IconFlask,
  IconPlayerPlay,
  IconRefresh,
  IconSparkles,
  IconX,
} from "@tabler/icons-react";
import { useState } from "react";
import type { AccountMode } from "../api/types";
import { runWords } from "../lib/mode";
import { useNavigate, useOutletContext } from "react-router-dom";
import { api } from "../api/client";
import type { StrategyEntry } from "../api/types";
import { HelpTip } from "../components/HelpTip";
import type { ShellContext } from "../components/Shell";
import { Empty, Loaded } from "../components/States";
import {
  GLOSSARY,
  pairLabel,
  shortDate,
  strategyMeta,
  timeframeWords,
} from "../lib/plainEnglish";
import { usePreferences } from "../lib/preferences";
import {
  formatDollars,
  readNumericField,
  strategyTradeability,
} from "../lib/riskMath";
import { SessionNotice, useSession } from "../lib/session";
import { useApi } from "../lib/useApi";

function RunStrategyModal({
  mode,
  accountMode,
  strategy,
  defaultBalance,
  onClose,
}: {
  mode: "backtest" | "replay";
  accountMode: AccountMode;
  strategy: StrategyEntry;
  defaultBalance: number;
  onClose: () => void;
}) {
  const navigate = useNavigate();
  const [pair, setPair] = useState(strategy.pairs[0] ?? "EURUSD");
  const [start, setStart] = useState("");
  const [end, setEnd] = useState("");
  const [balance, setBalance] = useState<string | number>(defaultBalance);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const meta = strategyMeta(strategy.name);
  const words = runWords(accountMode);

  const dataApi = useApi(() => api.dataStatus(pair), `modal-data:${pair}`);
  const storedRange =
    dataApi.state.status === "ready"
      ? (dataApi.state.data.timeframes.find(
          (t) => t.timeframe === strategy.timeframe && t.bars > 0,
        ) ?? dataApi.state.data.timeframes.find((t) => t.bars > 0))
      : undefined;
  const noData = dataApi.state.status === "ready" && storedRange === undefined;

  const defaultStart =
    mode === "replay" ? (storedRange?.first_time?.slice(0, 10) ?? "") : "";
  const defaultEnd =
    mode === "replay" ? (storedRange?.last_time?.slice(0, 10) ?? "") : "";
  const effectiveStart = start || defaultStart;
  const effectiveEnd = end || defaultEnd;

  const submit = async () => {
    setBusy(true);
    setError(null);
    try {
      if (mode === "backtest") {
        await api.startJob({
          kind: "backtest",
          params: {
            spec: strategy.path,
            baselines: false,
            pair,
            ...(effectiveStart ? { start: effectiveStart } : {}),
            ...(effectiveEnd ? { end: effectiveEnd } : {}),
          },
        });
        notifications.show({
          color: "indigo",
          title: `Testing ${meta.title}`,
          message: "Running on past prices. Results will appear shortly.",
        });
      } else {
        await api.startJob({
          kind: "replay",
          params: {
            spec: strategy.path,
            pair,
            start: effectiveStart,
            end: effectiveEnd,
            balance: String(balance),
          },
        });
        notifications.show({
          color: "indigo",
          title: `Starting ${words.lower}`,
          message: `${meta.title} is replaying ${pairLabel(pair)} with ${formatDollars(Number(balance))}.`,
        });
      }
      onClose();
      void navigate("/results?tab=activity");
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal
      opened
      onClose={onClose}
      title={
        mode === "backtest"
          ? `Test ${meta.title} on history`
          : `${words.title}: ${meta.title}`
      }
    >
      <Stack gap="md">
        <Text size="sm" c="dimmed">
          {mode === "backtest"
            ? "Runs quickly on saved price history to show if this idea made or lost money."
            : `Replays the entire trading desk bar by bar, including every safety check and decision reason. ${accountMode === "demo" ? "It uses fake money." : "It places no orders and never touches your account."}`}
        </Text>

        {noData ? (
          <Alert
            color="yellow"
            variant="light"
            title={`No ${pairLabel(pair)} price data yet`}
          >
            <Stack gap="xs">
              <Text size="xs">
                Download price history before testing this strategy.
              </Text>
              <Button
                size="xs"
                variant="light"
                onClick={() => {
                  onClose();
                  void navigate("/data");
                }}
              >
                Go to Market data
              </Button>
            </Stack>
          </Alert>
        ) : (
          storedRange?.first_time &&
          storedRange.last_time && (
            <Text size="xs" c="dimmed">
              Saved {pairLabel(pair)} data: {shortDate(storedRange.first_time)}{" "}
              to {shortDate(storedRange.last_time)}
              {mode === "backtest"
                ? " — leave dates blank to test all of it."
                : "."}
            </Text>
          )
        )}

        <Select
          label="Currency pair"
          value={pair}
          onChange={(v) => {
            if (v) {
              setPair(v);
              setStart("");
              setEnd("");
            }
          }}
          data={strategy.pairs.map((p) => ({ value: p, label: pairLabel(p) }))}
        />

        <Group grow>
          <TextInput
            label={mode === "backtest" ? "Start date (optional)" : "Start date"}
            type="date"
            value={effectiveStart}
            onChange={(e) => {
              setStart(e.target.value);
            }}
          />
          <TextInput
            label={mode === "backtest" ? "End date (optional)" : "End date"}
            type="date"
            value={effectiveEnd}
            onChange={(e) => {
              setEnd(e.target.value);
            }}
          />
        </Group>

        {mode === "replay" && (
          <NumberInput
            label={words.balanceLabel}
            prefix="$"
            min={1}
            thousandSeparator=","
            value={balance}
            onChange={(v) => {
              setBalance(v === "" ? defaultBalance : v);
            }}
          />
        )}

        {error && (
          <Alert color="red" variant="light" role="alert">
            {error}
          </Alert>
        )}

        <Group justify="flex-end">
          <Button variant="subtle" onClick={onClose} disabled={busy}>
            Cancel
          </Button>
          <Button
            loading={busy}
            disabled={
              noData ||
              (mode === "replay" && (!effectiveStart || !effectiveEnd))
            }
            leftSection={
              mode === "backtest" ? (
                <IconFlask size={16} />
              ) : (
                <IconPlayerPlay size={16} />
              )
            }
            onClick={() => {
              void submit();
            }}
          >
            {mode === "backtest" ? "Start test" : `Start ${words.lower}`}
          </Button>
        </Group>
      </Stack>
    </Modal>
  );
}

export function StrategiesPage() {
  const navigate = useNavigate();
  const { active: hasSession } = useSession();
  const { riskSettings, mode } = useOutletContext<ShellContext>();
  const { balance } = usePreferences();
  const { state } = useApi(api.strategies, "strategies");

  const [modal, setModal] = useState<{
    mode: "backtest" | "replay";
    entry: StrategyEntry;
  } | null>(null);
  const [validating, setValidating] = useState(false);

  const riskPct = riskSettings?.valid
    ? readNumericField(riskSettings.fields, "per_trade.risk_pct")
    : null;
  const leverageSet =
    riskSettings?.valid === true &&
    !riskSettings.fields.some(
      (f) => f.path === "leverage.max_leverage" && f.value === null,
    );

  const validateAll = async () => {
    setValidating(true);
    try {
      await api.startJob({ kind: "strategy_validate", params: { paths: [] } });
      notifications.show({
        color: "indigo",
        title: "Checking all strategies",
        message: "See Results → Activity for the report.",
      });
    } catch (e) {
      notifications.show({
        color: "red",
        title: "Could not start check",
        message: e instanceof Error ? e.message : String(e),
      });
    } finally {
      setValidating(false);
    }
  };

  return (
    <Stack gap="lg">
      <PageHeader
        title="Strategies"
        description={`Pick an idea to test on past prices or replay in a full ${runWords(mode).lower}.`}
        badge={
          <HelpTip text={GLOSSARY.backtest} label="What is a history test?" />
        }
        actions={
          <Button
            variant="light"
            size="sm"
            leftSection={<IconRefresh size={16} />}
            loading={validating}
            disabled={!hasSession}
            onClick={() => {
              void validateAll();
            }}
          >
            Check all strategies
          </Button>
        }
      />

      <SessionNotice />

      <Loaded state={state}>
        {(data) =>
          data.strategies.length === 0 ? (
            <Empty
              title="No strategies found"
              actionLabel="Go to Get started"
              onAction={() => {
                void navigate("/get-started");
              }}
            >
              Add a strategy file to strategies/inbox or check that the starter
              baselines are present.
            </Empty>
          ) : (
            <SimpleGrid cols={{ base: 1, md: 2 }} spacing="md">
              {data.strategies.map((entry) => {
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
                  <Card key={entry.path} aria-label={entry.name ?? entry.path}>
                    <Stack gap="sm" h="100%" justify="space-between">
                      <Stack gap="xs">
                        <Group
                          justify="space-between"
                          align="flex-start"
                          wrap="nowrap"
                        >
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
                              entry.ok ? (
                                <IconCheck size={11} />
                              ) : (
                                <IconX size={11} />
                              )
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
                            Typical stop: {meta.stopPips[0]}–{meta.stopPips[1]}{" "}
                            pips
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
                              <Text
                                size="xs"
                                fw={600}
                                className={
                                  latest.metrics.net_pnl > 0
                                    ? "gain"
                                    : latest.metrics.net_pnl < 0
                                      ? "loss"
                                      : ""
                                }
                              >
                                {formatDollars(latest.metrics.net_pnl, {
                                  signed: true,
                                  exact: true,
                                })}{" "}
                                · {latest.metrics.trades}{" "}
                                {latest.metrics.trades === 1
                                  ? "trade"
                                  : "trades"}
                              </Text>
                            </Group>
                          ) : (
                            <Text size="xs" c="dimmed">
                              Not tested yet — run a history test to see how it
                              performs.
                            </Text>
                          )}
                        </Card>
                      </Stack>

                      <Stack gap="xs">
                        <Group grow>
                          <Button
                            variant="filled"
                            disabled={!hasSession || !entry.ok}
                            leftSection={<IconFlask size={16} />}
                            onClick={() => {
                              setModal({ mode: "backtest", entry });
                            }}
                          >
                            Test on history
                          </Button>
                          <Button
                            variant="light"
                            disabled={!hasSession || !entry.ok}
                            leftSection={<IconPlayerPlay size={16} />}
                            onClick={() => {
                              setModal({ mode: "replay", entry });
                            }}
                          >
                            {runWords(mode).title}
                          </Button>
                        </Group>
                        {entry.name && (
                          <Group grow>
                            <Button
                              variant="subtle"
                              size="xs"
                              leftSection={<IconChartCandle size={14} />}
                              onClick={() => {
                                const params = new URLSearchParams({
                                  strategy: entry.name ?? "",
                                  symbol: entry.pairs[0] ?? "EURUSD",
                                  ...(entry.timeframe
                                    ? { timeframe: entry.timeframe }
                                    : {}),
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
              })}
            </SimpleGrid>
          )
        }
      </Loaded>

      {modal && (
        <RunStrategyModal
          mode={modal.mode}
          accountMode={mode}
          strategy={modal.entry}
          defaultBalance={balance}
          onClose={() => {
            setModal(null);
          }}
        />
      )}
    </Stack>
  );
}
