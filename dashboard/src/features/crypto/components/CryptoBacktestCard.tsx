import {
  Alert,
  Badge,
  Button,
  Card,
  Group,
  SegmentedControl,
  Select,
  SimpleGrid,
  Stack,
  Tabs,
  Text,
  Title,
} from "@mantine/core";
import { IconAlertTriangle, IconPlayerPlay } from "@tabler/icons-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { api } from "@/api/client";
import { Stat } from "@/components/ui/Layout";
import type { Job } from "@/types/api";
import type {
  CryptoBacktestJobResult,
  CryptoFundingCaptureJobResult,
  CryptoFundingCaptureSymbol,
  CryptoFundingCaptureTimeframe,
  CryptoStrategyView,
} from "@/types/crypto";

const PERP_SYMBOLS: readonly CryptoFundingCaptureSymbol[] = ["BTCUSDT", "ETHUSDT"];
const FUNDING_TIMEFRAMES: readonly CryptoFundingCaptureTimeframe[] = ["H4", "H1"];
const POLL_INTERVAL_MS = 500;
const MAX_POLL_ATTEMPTS = 60;

function isTerminal(status: Job["status"]): boolean {
  return status === "done" || status === "failed" || status === "cancelled";
}

function isCryptoBacktestResult(result: unknown): result is CryptoBacktestJobResult {
  return (
    result !== null &&
    typeof result === "object" &&
    "kind" in result &&
    (result as { kind?: unknown }).kind === "crypto_backtest"
  );
}

function isCryptoFundingCaptureResult(
  result: unknown,
): result is CryptoFundingCaptureJobResult {
  return (
    result !== null &&
    typeof result === "object" &&
    "kind" in result &&
    (result as { kind?: unknown }).kind === "crypto_funding_capture"
  );
}

function formatSignedPct(value: number, decimals = 2): string {
  const sign = value > 0 ? "+" : "";
  return `${sign}${value.toFixed(decimals)}%`;
}

function formatPct(value: number, decimals = 1): string {
  return `${value.toFixed(decimals)}%`;
}

function formatUsd(value: number, signed = false): string {
  const abs = Math.abs(value).toFixed(2);
  if (value < 0) return `-$${abs}`;
  if (signed && value > 0) return `+$${abs}`;
  return `$${abs}`;
}

async function pollUntilTerminal(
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

function BenchmarkBadge({ beats }: { beats: boolean }) {
  return (
    <Badge color={beats ? "teal" : "yellow"} variant="light">
      {beats ? "Beats BTC Buy-and-Hold" : "Below BTC Buy-and-Hold"}
    </Badge>
  );
}

export function CryptoBacktestCard({
  strategies,
  hasSession,
}: {
  strategies: CryptoStrategyView[];
  hasSession: boolean;
}) {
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

  // Strategies A & C state
  const [selectedSpec, setSelectedSpec] = useState<string>(
    () => validStrategies[0]?.path ?? "",
  );
  const effectiveSpec =
    validStrategies.some((s) => s.path === selectedSpec)
      ? selectedSpec
      : (validStrategies[0]?.path ?? "");
  const [btSymbol, setBtSymbol] = useState<CryptoFundingCaptureSymbol>("BTCUSDT");
  const [btRunning, setBtRunning] = useState(false);
  const [btError, setBtError] = useState<string | null>(null);
  const [btResult, setBtResult] = useState<CryptoBacktestJobResult | null>(null);

  // Strategy B (Funding Capture) state
  const [fcSymbol, setFcSymbol] = useState<CryptoFundingCaptureSymbol>("BTCUSDT");
  const [fcTimeframe, setFcTimeframe] = useState<CryptoFundingCaptureTimeframe>("H4");
  const [fcRunning, setFcRunning] = useState(false);
  const [fcError, setFcError] = useState<string | null>(null);
  const [fcResult, setFcResult] = useState<CryptoFundingCaptureJobResult | null>(null);

  const handleRunBacktest = async () => {
    if (!effectiveSpec) return;
    setBtRunning(true);
    setBtError(null);
    try {
      const submitted = await api.runCryptoBacktest({
        spec: effectiveSpec,
        symbol: btSymbol,
      });
      const finalJob = await pollUntilTerminal(
        submitted,
        () => mountedRef.current,
      );
      if (!mountedRef.current) return;
      if (!isTerminal(finalJob.status)) {
        setBtResult(null);
        setBtError(
          `Backtest is still ${finalJob.status} (job ${finalJob.id}). Check Results → Activity for progress.`,
        );
      } else if (finalJob.status === "failed" || finalJob.status === "cancelled") {
        setBtResult(null);
        setBtError(finalJob.error ?? `Backtest ${finalJob.status}.`);
      } else if (isCryptoBacktestResult(finalJob.result)) {
        setBtResult(finalJob.result);
      } else {
        setBtResult(null);
        setBtError("Backtest finished without a crypto backtest result.");
      }
    } catch (e) {
      if (!mountedRef.current) return;
      setBtResult(null);
      setBtError(e instanceof Error ? e.message : String(e));
    } finally {
      if (mountedRef.current) setBtRunning(false);
    }
  };

  const handleRunFundingCapture = async () => {
    setFcRunning(true);
    setFcError(null);
    try {
      const submitted = await api.runCryptoFundingCapture({
        perp_symbol: fcSymbol,
        timeframe: fcTimeframe,
      });
      const finalJob = await pollUntilTerminal(
        submitted,
        () => mountedRef.current,
      );
      if (!mountedRef.current) return;
      if (!isTerminal(finalJob.status)) {
        setFcResult(null);
        setFcError(
          `Strategy B is still ${finalJob.status} (job ${finalJob.id}). Check Results → Activity for progress.`,
        );
      } else if (finalJob.status === "failed" || finalJob.status === "cancelled") {
        setFcResult(null);
        setFcError(finalJob.error ?? `Strategy B job ${finalJob.status}.`);
      } else if (isCryptoFundingCaptureResult(finalJob.result)) {
        setFcResult(finalJob.result);
      } else {
        setFcResult(null);
        setFcError("Strategy B finished without a funding capture result.");
      }
    } catch (e) {
      if (!mountedRef.current) return;
      setFcResult(null);
      setFcError(e instanceof Error ? e.message : String(e));
    } finally {
      if (mountedRef.current) setFcRunning(false);
    }
  };

  return (
    <Card data-testid="crypto-backtest-card">
      <Stack gap="md">
        <Stack gap={2}>
          <Title order={4}>Crypto backtesting &amp; Strategy B</Title>
          <Text size="sm" c="dimmed">
            Run directional crypto strategies (A &amp; C) or delta-neutral spot+perp
            funding capture (Strategy B) against the BTC buy-and-hold benchmark.
          </Text>
        </Stack>

        <Tabs defaultValue="directional">
          <Tabs.List>
            <Tabs.Tab value="directional">Strategies A &amp; C</Tabs.Tab>
            <Tabs.Tab value="funding">Strategy B (Funding Capture)</Tabs.Tab>
          </Tabs.List>

          <Tabs.Panel value="directional" pt="md">
            <Stack gap="md">
              <Group gap="sm" align="flex-end" wrap="wrap">
                <Select
                  label="Strategy"
                  aria-label="Crypto strategy"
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
                    aria-label="Backtest symbol"
                    value={btSymbol}
                    onChange={(v) => {
                      setBtSymbol(v);
                    }}
                    data={PERP_SYMBOLS.map((s) => ({ label: s, value: s }))}
                  />
                </Stack>
                <Button
                  size="sm"
                  leftSection={<IconPlayerPlay size={16} />}
                  loading={btRunning}
                  disabled={!hasSession || validStrategies.length === 0}
                  onClick={() => {
                    void handleRunBacktest();
                  }}
                >
                  Run Crypto Backtest
                </Button>
              </Group>

              {btError && (
                <Alert
                  color="red"
                  variant="light"
                  role="alert"
                  icon={<IconAlertTriangle size={16} />}
                >
                  {btError}
                </Alert>
              )}

              {btResult && (
                <Stack gap="sm" data-testid="crypto-backtest-result">
                  <Group justify="space-between" wrap="wrap" gap="xs">
                    <Text size="sm" fw={600}>
                      {btResult.strategy} · {btResult.symbol} ({btResult.timeframe})
                    </Text>
                    <BenchmarkBadge beats={btResult.beats_benchmark} />
                  </Group>

                  <SimpleGrid cols={{ base: 2, sm: 3, lg: 5 }} spacing="md">
                    <Stat
                      label="Net P&L"
                      value={formatUsd(btResult.net_pnl, true)}
                    />
                    <Stat
                      label="Return %"
                      value={formatSignedPct(btResult.return_pct)}
                    />
                    <Stat
                      label="Sharpe (365d)"
                      value={btResult.sharpe.toFixed(2)}
                    />
                    <Stat
                      label="Max Drawdown %"
                      value={formatPct(btResult.max_drawdown_pct, 2)}
                    />
                    <Stat label="Trades" value={String(btResult.trades)} />
                    <Stat
                      label="Win Rate %"
                      value={formatPct(btResult.win_rate_pct, 1)}
                    />
                    <Stat
                      label="Total Fees"
                      value={formatUsd(btResult.total_fees)}
                    />
                    <Stat
                      label="Funding P&L"
                      value={formatUsd(btResult.total_funding_pnl, true)}
                    />
                    <Stat
                      label="BTC Benchmark"
                      value={formatSignedPct(btResult.benchmark_return_pct)}
                      hint={`Sharpe ${btResult.benchmark_sharpe.toFixed(2)}`}
                    />
                  </SimpleGrid>
                </Stack>
              )}
            </Stack>
          </Tabs.Panel>

          <Tabs.Panel value="funding" pt="md">
            <Stack gap="md">
              <Group gap="sm" align="flex-end" wrap="wrap">
                <Stack gap={4}>
                  <Text size="xs" fw={500}>
                    Perp symbol
                  </Text>
                  <SegmentedControl
                    size="xs"
                    aria-label="Strategy B symbol"
                    value={fcSymbol}
                    onChange={(v) => {
                      setFcSymbol(v);
                    }}
                    data={PERP_SYMBOLS.map((s) => ({ label: s, value: s }))}
                  />
                </Stack>
                <Stack gap={4}>
                  <Text size="xs" fw={500}>
                    Timeframe
                  </Text>
                  <SegmentedControl
                    size="xs"
                    aria-label="Strategy B timeframe"
                    value={fcTimeframe}
                    onChange={(v) => {
                      setFcTimeframe(v);
                    }}
                    data={FUNDING_TIMEFRAMES.map((tf) => ({
                      label: tf,
                      value: tf,
                    }))}
                  />
                </Stack>
                <Button
                  size="sm"
                  leftSection={<IconPlayerPlay size={16} />}
                  loading={fcRunning}
                  disabled={!hasSession}
                  onClick={() => {
                    void handleRunFundingCapture();
                  }}
                >
                  Run Strategy B
                </Button>
              </Group>

              {fcError && (
                <Alert
                  color="red"
                  variant="light"
                  role="alert"
                  icon={<IconAlertTriangle size={16} />}
                >
                  {fcError}
                </Alert>
              )}

              {fcResult && (
                <Stack gap="sm" data-testid="crypto-funding-capture-result">
                  <Group justify="space-between" wrap="wrap" gap="xs">
                    <Text size="sm" fw={600}>
                      {fcResult.perp_symbol} / {fcResult.spot_symbol} (
                      {fcResult.timeframe})
                    </Text>
                    <BenchmarkBadge beats={fcResult.beats_benchmark} />
                  </Group>

                  <SimpleGrid cols={{ base: 2, sm: 3, lg: 4 }} spacing="md">
                    <Stat
                      label="Net P&L"
                      value={formatUsd(fcResult.net_pnl, true)}
                    />
                    <Stat
                      label="Return %"
                      value={formatSignedPct(fcResult.return_pct)}
                    />
                    <Stat
                      label="Funding Collected"
                      value={formatUsd(fcResult.total_funding_pnl)}
                    />
                    <Stat
                      label="Total Fees"
                      value={formatUsd(fcResult.total_fees)}
                    />
                    <Stat
                      label="Sharpe (365d)"
                      value={fcResult.sharpe.toFixed(2)}
                    />
                    <Stat
                      label="Max Drawdown %"
                      value={formatPct(fcResult.max_drawdown_pct, 2)}
                    />
                    <Stat label="Trades" value={String(fcResult.trades)} />
                    <Stat
                      label="BTC Benchmark"
                      value={formatSignedPct(fcResult.benchmark_return_pct)}
                      hint={`Sharpe ${fcResult.benchmark_sharpe.toFixed(2)}`}
                    />
                  </SimpleGrid>
                </Stack>
              )}
            </Stack>
          </Tabs.Panel>
        </Tabs>
      </Stack>
    </Card>
  );
}
