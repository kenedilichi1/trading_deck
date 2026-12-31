import {
  Alert,
  Badge,
  Button,
  Card,
  Group,
  List,
  SegmentedControl,
  Select,
  SimpleGrid,
  Stack,
  Text,
  Title,
} from "@mantine/core";
import { notifications } from "@mantine/notifications";
import {
  IconAlertTriangle,
  IconCheck,
  IconPlayerPlay,
} from "@tabler/icons-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { api } from "@/api/client";
import { Stat } from "@/components/ui/Layout";
import type { Job } from "@/types/api";
import type {
  CryptoRunStepParams,
  CryptoRunStepResult,
  CryptoStrategyView,
} from "@/types/crypto";
import { utcLabel } from "@/utils/utcLabel";

type CycleSymbol = CryptoRunStepParams["symbol"];
type ExecutionMode = CryptoRunStepParams["execution_mode"];
type BarsSource = CryptoRunStepParams["bars_source"];

const CYCLE_SYMBOLS: readonly CycleSymbol[] = [
  "BTCUSDT",
  "ETHUSDT",
  "SOLUSDT",
  "BTCUSDT_SPOT",
  "ETHUSDT_SPOT",
  "SOLUSDT_SPOT",
];
const DEFAULT_POLL_INTERVAL_MS = 500;
const DEFAULT_MAX_POLL_ATTEMPTS = 60;

function isCycleSymbol(value: string): value is CycleSymbol {
  return (CYCLE_SYMBOLS as readonly string[]).includes(value);
}

function isSpotSymbol(symbol: CycleSymbol): boolean {
  return symbol.endsWith("_SPOT");
}

function isExecutionMode(value: string): value is ExecutionMode {
  return value === "dry_run" || value === "testnet" || value === "spot_paper";
}

function executionModeLabel(mode: ExecutionMode): string {
  if (mode === "testnet") return "Testnet";
  if (mode === "spot_paper") return "Spot Paper ($20)";
  return "Dry-Run";
}

function isBarsSource(value: string): value is BarsSource {
  return value === "live" || value === "stored";
}

function isTerminal(status: Job["status"]): boolean {
  return status === "done" || status === "failed" || status === "cancelled";
}

function isCryptoRunStepResult(result: unknown): result is CryptoRunStepResult {
  return (
    result !== null &&
    typeof result === "object" &&
    "kind" in result &&
    (result as { kind?: unknown }).kind === "crypto_run_step"
  );
}

function outcomeBadge(result: CryptoRunStepResult): {
  label: string;
  color: string;
} {
  if (result.outcome === "emergency_closed") {
    return { label: "EMERGENCY CLOSED", color: "red" };
  }
  if (result.halted) return { label: "HALTED", color: "red" };
  if (result.position_action === "closed") {
    return { label: "POSITION CLOSED", color: "teal" };
  }
  if (result.position_action === "dry_run_close") {
    return { label: "DRY RUN CLOSE", color: "cyan" };
  }
  if (result.position_action === "stop_tightened") {
    return { label: "STOP TIGHTENED", color: "teal" };
  }
  if (result.position_action === "dry_run_stop_tightened") {
    return { label: "DRY RUN STOP TIGHTENED", color: "cyan" };
  }
  if (result.position_action === "hold") {
    return { label: "POSITION HELD", color: "gray" };
  }
  if (result.outcome === "filled") return { label: "FILLED", color: "teal" };
  if (result.outcome === "dry_run") return { label: "DRY RUN", color: "cyan" };
  if (result.outcome === "rejected") {
    return { label: "REJECTED", color: "orange" };
  }
  if (result.warming_up) return { label: "WARMING UP", color: "gray" };
  return { label: "NO SIGNAL", color: "gray" };
}

async function pollUntilTerminal(
  initial: Job,
  isMounted: () => boolean,
  pollIntervalMs: number,
  maxPollAttempts: number,
): Promise<Job> {
  if (isTerminal(initial.status)) return initial;
  let latest = initial;
  for (let attempt = 0; attempt < maxPollAttempts; attempt += 1) {
    await new Promise((resolve) => setTimeout(resolve, pollIntervalMs));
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

export interface CryptoRunStepCardProps {
  strategies: CryptoStrategyView[];
  hasSession: boolean;
  effectiveKilled: boolean;
  onCompleted: () => void;
  pollIntervalMs?: number;
  maxPollAttempts?: number;
}

export function CryptoRunStepCard({
  strategies,
  hasSession,
  effectiveKilled,
  onCompleted,
  pollIntervalMs = DEFAULT_POLL_INTERVAL_MS,
  maxPollAttempts = DEFAULT_MAX_POLL_ATTEMPTS,
}: CryptoRunStepCardProps) {
  const validStrategies = useMemo(
    () => strategies.filter((s) => s.ok),
    [strategies],
  );
  const mountedRef = useRef(true);
  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  const [selectedSpec, setSelectedSpec] = useState<string>(
    () => validStrategies[0]?.path ?? "",
  );
  const effectiveSpec = validStrategies.some((s) => s.path === selectedSpec)
    ? selectedSpec
    : (validStrategies[0]?.path ?? "");

  const [symbol, setSymbol] = useState<CycleSymbol>("BTCUSDT");
  const [executionMode, setExecutionMode] = useState<ExecutionMode>("dry_run");
  const [barsSource, setBarsSource] = useState<BarsSource>("live");
  const [running, setRunning] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<CryptoRunStepResult | null>(null);

  const spotSelected = isSpotSymbol(symbol);

  const handleSymbolChange = (next: CycleSymbol) => {
    setSymbol(next);
    if (isSpotSymbol(next) && executionMode === "testnet") {
      setExecutionMode("spot_paper");
    } else if (!isSpotSymbol(next) && executionMode === "spot_paper") {
      setExecutionMode("dry_run");
    }
  };

  const handleRunCycle = async () => {
    if (!effectiveSpec) return;
    setRunning(true);
    setError(null);
    try {
      const submitted = await api.runCryptoStep({
        spec: effectiveSpec,
        symbol,
        execution_mode: executionMode,
        bars_source: barsSource,
      });
      notifications.show({
        color: "teal",
        icon: <IconCheck size={16} />,
        title: "Crypto cycle queued",
        message: `Running ${symbol} (${executionModeLabel(executionMode)}, ${barsSource} bars) · job ${submitted.id}.`,
      });
      const finalJob = await pollUntilTerminal(
        submitted,
        () => mountedRef.current,
        pollIntervalMs,
        maxPollAttempts,
      );
      if (!mountedRef.current) return;
      if (!isTerminal(finalJob.status)) {
        setResult(null);
        setError(
          `Crypto cycle timed out while still ${finalJob.status} (job ${finalJob.id}). Check Results → Activity for progress.`,
        );
      } else if (
        finalJob.status === "failed" ||
        finalJob.status === "cancelled"
      ) {
        setResult(null);
        setError(finalJob.error ?? `Crypto cycle ${finalJob.status}.`);
      } else if (isCryptoRunStepResult(finalJob.result)) {
        setResult(finalJob.result);
        onCompleted();
      } else {
        setResult(null);
        setError("Crypto cycle finished without a cycle result.");
      }
    } catch (e) {
      if (!mountedRef.current) return;
      setResult(null);
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      if (mountedRef.current) setRunning(false);
    }
  };

  const badge = result ? outcomeBadge(result) : null;
  const showOrderDetails =
    result !== null &&
    (result.signal_found ||
      (result.qty !== "" && result.qty !== "0") ||
      Boolean(result.entry_price) ||
      Boolean(result.stop_loss));
  const reasons = result?.reasons ?? [];

  return (
    <Card data-testid="crypto-run-step-card">
      <Stack gap="md">
        <Stack gap={2}>
          <Title order={4}>Crypto cycle runner</Title>
          <Text size="sm" c="dimmed">
            Evaluate the latest closed bar through the strategy, crypto risk
            manager, and executor in Dry-Run, Spot Paper ($20), or Testnet mode.
          </Text>
        </Stack>

        {effectiveKilled && (
          <Alert
            color="red"
            variant="light"
            role="alert"
            icon={<IconAlertTriangle size={16} />}
          >
            Trading is halted by the crypto or global kill switch. Clear it on
            Safety before running a cycle.
          </Alert>
        )}

        {executionMode === "testnet" && (
          <Alert
            color="orange"
            variant="light"
            role="status"
            icon={<IconAlertTriangle size={16} />}
          >
            Testnet mode places real Gate.io testnet orders with mandatory
            post-fill stop-loss verification. Real money live mode is disabled.
          </Alert>
        )}

        <Group gap="sm" align="flex-end" wrap="wrap">
          <Select
            label="Strategy"
            aria-label="Cycle strategy"
            size="sm"
            w={240}
            value={effectiveSpec}
            onChange={(val) => {
              if (val !== null) setSelectedSpec(val);
            }}
            data={validStrategies.map((s) => ({
              value: s.path,
              label: s.name,
            }))}
            disabled={validStrategies.length === 0}
          />

          <Stack gap={4}>
            <Text size="xs" fw={500}>
              Symbol
            </Text>
            <SegmentedControl
              size="xs"
              aria-label="Cycle symbol"
              value={symbol}
              onChange={(v) => {
                if (isCycleSymbol(v)) handleSymbolChange(v);
              }}
              data={CYCLE_SYMBOLS.map((s) => ({ label: s, value: s }))}
            />
          </Stack>

          <Stack gap={4}>
            <Text size="xs" fw={500}>
              Execution mode
            </Text>
            <SegmentedControl
              size="xs"
              aria-label="Execution mode"
              value={executionMode}
              onChange={(v) => {
                if (isExecutionMode(v)) setExecutionMode(v);
              }}
              data={[
                { label: "Dry-Run", value: "dry_run" },
                {
                  label: "Spot Paper ($20)",
                  value: "spot_paper",
                  disabled: !spotSelected,
                },
                {
                  label: "Testnet",
                  value: "testnet",
                  disabled: spotSelected,
                },
              ]}
            />
          </Stack>

          <Stack gap={4}>
            <Text size="xs" fw={500}>
              Bars source
            </Text>
            <SegmentedControl
              size="xs"
              aria-label="Cycle bars source"
              value={barsSource}
              onChange={(v) => {
                if (isBarsSource(v)) setBarsSource(v);
              }}
              data={[
                { label: "Live Gate.io", value: "live" },
                { label: "Stored", value: "stored" },
              ]}
            />
          </Stack>

          <Button
            size="sm"
            leftSection={<IconPlayerPlay size={16} />}
            loading={running}
            disabled={
              !hasSession || effectiveKilled || !effectiveSpec || running
            }
            onClick={() => {
              void handleRunCycle();
            }}
          >
            Run Crypto Cycle
          </Button>
        </Group>

        {spotSelected && (
          <Text size="xs" c="dimmed">
            Gate.io testnet is futures-only; spot pairs run in Spot Paper ($20)
            or Dry-Run mode.
          </Text>
        )}

        {error && (
          <Alert
            color="red"
            variant="light"
            role="alert"
            icon={<IconAlertTriangle size={16} />}
          >
            {error}
          </Alert>
        )}

        {result && badge && (
          <Stack gap="sm" data-testid="crypto-run-step-result">
            <Group justify="space-between" wrap="wrap" gap="xs">
              <Text size="sm" fw={600}>
                {result.strategy} · {result.symbol} ({result.timeframe})
              </Text>
              <Badge color={badge.color} variant="light">
                {badge.label}
              </Badge>
            </Group>

            <SimpleGrid cols={{ base: 2, sm: 3, lg: 4 }} spacing="md">
              <Stat
                label="Bars evaluated"
                value={String(result.bars_evaluated)}
                hint={
                  result.last_closed_bar_time
                    ? utcLabel(result.last_closed_bar_time)
                    : "No closed bar"
                }
              />
              <Stat label="Equity" value={`${result.equity_usdt} USDT`} />
              <Stat
                label="Signal"
                value={
                  result.signal_found && result.signal_side
                    ? result.signal_side.toUpperCase()
                    : "None"
                }
              />
              {showOrderDetails && (
                <Stat
                  label="Qty"
                  value={result.qty}
                  hint={
                    result.entry_price || result.stop_loss
                      ? `Entry ${result.entry_price ?? "—"} / Stop ${result.stop_loss ?? "—"}`
                      : undefined
                  }
                />
              )}
            </SimpleGrid>

            {result.halt_reason && (
              <Alert
                color="red"
                variant="light"
                icon={<IconAlertTriangle size={16} />}
              >
                Halt reason: {result.halt_reason}
              </Alert>
            )}

            {reasons.length > 0 && (
              <Stack gap={4}>
                <Text size="xs" fw={600} c="dimmed">
                  Decision reasons
                </Text>
                <List size="sm" spacing={2}>
                  {reasons.map((reason, idx) => (
                    <List.Item key={`${reason}-${idx}`}>{reason}</List.Item>
                  ))}
                </List>
              </Stack>
            )}
          </Stack>
        )}
      </Stack>
    </Card>
  );
}
