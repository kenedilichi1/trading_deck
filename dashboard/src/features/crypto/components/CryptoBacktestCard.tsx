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
  Table,
  Tabs,
  Text,
  Title,
} from "@mantine/core";
import { IconAlertTriangle, IconCheck, IconPlayerPlay } from "@tabler/icons-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { api } from "@/api/client";
import { Stat } from "@/components/ui/Layout";
import { ConsistencyChecks } from "@/components/ConsistencyChecks";
import type { Job } from "@/types/api";
import type {
  CryptoBacktestJobResult,
  CryptoFundingCaptureJobResult,
  CryptoFundingCaptureSymbol,
  CryptoFundingCaptureTimeframe,
  CryptoStrategyView,
  CryptoSymbol,
  CryptoValidateJobResult,
} from "@/types/crypto";

const PERP_SYMBOLS: readonly CryptoFundingCaptureSymbol[] = [
  "BTCUSDT",
  "ETHUSDT",
  "SOLUSDT",
];
const ALL_CRYPTO_SYMBOLS: readonly CryptoSymbol[] = [
  "BTCUSDT",
  "ETHUSDT",
  "SOLUSDT",
  "BTCUSDT_SPOT",
  "ETHUSDT_SPOT",
  "SOLUSDT_SPOT",
];
const FUNDING_TIMEFRAMES: readonly CryptoFundingCaptureTimeframe[] = ["H4", "H1"];
const VALIDATION_FOLDS = ["2", "3", "4"] as const;
type ValidationFoldOption = (typeof VALIDATION_FOLDS)[number];
const POLL_INTERVAL_MS = 500;
const MAX_POLL_ATTEMPTS = 60;

function isPerpSymbol(value: string): value is CryptoFundingCaptureSymbol {
  return value === "BTCUSDT" || value === "ETHUSDT" || value === "SOLUSDT";
}

function isCryptoSymbol(value: string): value is CryptoSymbol {
  return (ALL_CRYPTO_SYMBOLS as readonly string[]).includes(value);
}

function isValidationFold(value: string): value is ValidationFoldOption {
  return value === "2" || value === "3" || value === "4";
}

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

function isCryptoValidateResult(result: unknown): result is CryptoValidateJobResult {
  return (
    result !== null &&
    typeof result === "object" &&
    "kind" in result &&
    (result as { kind?: unknown }).kind === "crypto_validate"
  );
}

function formatSignedPct(value: number, decimals = 2): string {
  const sign = value > 0 ? "+" : "";
  return `${sign}${value.toFixed(decimals)}%`;
}

function formatSignedR(value: number, decimals = 2): string {
  const sign = value > 0 ? "+" : "";
  return `${sign}${value.toFixed(decimals)}R`;
}

function formatWindow(startIso: string, endIso: string): string {
  return `${startIso.slice(0, 10)} → ${endIso.slice(0, 10)}`;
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
  const [btSymbol, setBtSymbol] = useState<CryptoSymbol>("BTCUSDT");
  const [btRunning, setBtRunning] = useState(false);
  const [btError, setBtError] = useState<string | null>(null);
  const [btResult, setBtResult] = useState<CryptoBacktestJobResult | null>(null);

  // Strategy B (Funding Capture) state
  const [fcSymbol, setFcSymbol] = useState<CryptoFundingCaptureSymbol>("BTCUSDT");
  const [fcTimeframe, setFcTimeframe] = useState<CryptoFundingCaptureTimeframe>("H4");
  const [fcRunning, setFcRunning] = useState(false);
  const [fcError, setFcError] = useState<string | null>(null);
  const [fcResult, setFcResult] = useState<CryptoFundingCaptureJobResult | null>(null);

  // Walk-Forward & Stress validation state
  const [valSelectedSpec, setValSelectedSpec] = useState<string>(
    () => validStrategies[0]?.path ?? "",
  );
  const valEffectiveSpec = validStrategies.some(
    (s) => s.path === valSelectedSpec,
  )
    ? valSelectedSpec
    : (validStrategies[0]?.path ?? "");
  const [valSymbol, setValSymbol] = useState<CryptoSymbol>("BTCUSDT");
  const [valFolds, setValFolds] = useState<ValidationFoldOption>("3");
  const [valRunning, setValRunning] = useState(false);
  const [valError, setValError] = useState<string | null>(null);
  const [valResult, setValResult] = useState<CryptoValidateJobResult | null>(null);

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

  const handleRunValidate = async () => {
    if (!valEffectiveSpec) return;
    setValRunning(true);
    setValError(null);
    try {
      const submitted = await api.runCryptoValidate({
        spec: valEffectiveSpec,
        symbol: valSymbol,
        n_folds: Number(valFolds),
      });
      const finalJob = await pollUntilTerminal(
        submitted,
        () => mountedRef.current,
      );
      if (!mountedRef.current) return;
      if (!isTerminal(finalJob.status)) {
        setValResult(null);
        setValError(
          `Validation timed out while still ${finalJob.status} (job ${finalJob.id}). Check Results → Activity for progress.`,
        );
      } else if (finalJob.status === "failed" || finalJob.status === "cancelled") {
        setValResult(null);
        setValError(finalJob.error ?? `Validation ${finalJob.status}.`);
      } else if (isCryptoValidateResult(finalJob.result)) {
        setValResult(finalJob.result);
      } else {
        setValResult(null);
        setValError("Validation finished without a crypto validation result.");
      }
    } catch (e) {
      if (!mountedRef.current) return;
      setValResult(null);
      setValError(e instanceof Error ? e.message : String(e));
    } finally {
      if (mountedRef.current) setValRunning(false);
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
            <Tabs.Tab value="validate">Walk-Forward &amp; Stress</Tabs.Tab>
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
                      if (isCryptoSymbol(v)) setBtSymbol(v);
                    }}
                    data={ALL_CRYPTO_SYMBOLS.map((s) => ({ label: s, value: s }))}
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
                      if (isPerpSymbol(v)) setFcSymbol(v);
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

          <Tabs.Panel value="validate" pt="md">
            <Stack gap="md">
              <Group gap="sm" align="flex-end" wrap="wrap">
                <Select
                  label="Strategy"
                  aria-label="Validation strategy"
                  size="sm"
                  w={240}
                  value={valEffectiveSpec}
                  onChange={(val) => {
                    if (val !== null) setValSelectedSpec(val);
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
                    aria-label="Validation symbol"
                    value={valSymbol}
                    onChange={(v) => {
                      if (isCryptoSymbol(v)) setValSymbol(v);
                    }}
                    data={ALL_CRYPTO_SYMBOLS.map((s) => ({ label: s, value: s }))}
                  />
                </Stack>
                <Stack gap={4}>
                  <Text size="xs" fw={500}>
                    Folds
                  </Text>
                  <SegmentedControl
                    size="xs"
                    aria-label="Walk-forward folds"
                    value={valFolds}
                    onChange={(v) => {
                      if (isValidationFold(v)) setValFolds(v);
                    }}
                    data={VALIDATION_FOLDS.map((f) => ({ label: f, value: f }))}
                  />
                </Stack>
                <Button
                  size="sm"
                  leftSection={<IconPlayerPlay size={16} />}
                  loading={valRunning}
                  disabled={!hasSession || !valEffectiveSpec || valRunning}
                  onClick={() => {
                    void handleRunValidate();
                  }}
                >
                  Run Walk-Forward &amp; Stress
                </Button>
              </Group>

              {valError && (
                <Alert
                  color="red"
                  variant="light"
                  role="alert"
                  icon={<IconAlertTriangle size={16} />}
                >
                  {valError}
                </Alert>
              )}

              {valResult && (
                <Stack gap="md" data-testid="crypto-validate-result">
                  <Group justify="space-between" wrap="wrap" gap="xs">
                    <Text size="sm" fw={600}>
                      {valResult.strategy} · {valResult.symbol} (
                      {valResult.timeframe})
                    </Text>
                    <Text size="xs" c="dimmed">
                      {valResult.bars_count} bars · {valResult.funding_count}{" "}
                      funding intervals
                    </Text>
                  </Group>
                  <ConsistencyChecks checks={valResult.consistency} />
                  <Alert
                    color={valResult.promotion_gate_passed ? "teal" : "red"}
                    variant="light"
                    icon={
                      valResult.promotion_gate_passed ? (
                        <IconCheck size={16} />
                      ) : (
                        <IconAlertTriangle size={16} />
                      )
                    }
                    title={
                      valResult.promotion_gate_passed
                        ? "Promotion gate passed"
                        : "Promotion gate failed"
                    }
                  >
                    {valResult.gate_reasons.length > 0 && (
                      <List size="sm" spacing={2}>
                        {valResult.gate_reasons.map((reason, idx) => (
                          <List.Item key={`${reason}-${idx}`}>
                            {reason}
                          </List.Item>
                        ))}
                      </List>
                    )}
                  </Alert>

                  <SimpleGrid cols={{ base: 2, sm: 3, lg: 6 }} spacing="md">
                    <Stat
                      label="OOS Return"
                      value={formatSignedPct(valResult.walk_forward.oos_return_pct)}
                    />
                    <Stat
                      label="OOS Expectancy (R)"
                      value={formatSignedR(valResult.walk_forward.oos_expectancy_r)}
                    />
                    <Stat
                      label="Positive Folds"
                      value={`${valResult.walk_forward.positive_folds}/${valResult.walk_forward.folds.length}`}
                    />
                    <Stat
                      label="MC p05 Expectancy (R)"
                      value={formatSignedR(
                        valResult.walk_forward.monte_carlo.p05_expectancy_r,
                      )}
                    />
                    <Stat
                      label="MC p95 Drawdown"
                      value={formatPct(
                        valResult.walk_forward.monte_carlo.p95_max_drawdown_pct,
                        2,
                      )}
                    />
                    <Stat
                      label="OOS Trades"
                      value={String(valResult.walk_forward.total_oos_trades)}
                    />
                  </SimpleGrid>

                  <Stack gap="xs">
                    <Text size="sm" fw={600}>
                      Walk-Forward Folds
                    </Text>
                    <Table.ScrollContainer minWidth={720}>
                      <Table striped highlightOnHover verticalSpacing="xs">
                        <Table.Thead>
                          <Table.Tr>
                            <Table.Th>Fold</Table.Th>
                            <Table.Th>OOS Window</Table.Th>
                            <Table.Th ta="right">Trades</Table.Th>
                            <Table.Th ta="right">Return</Table.Th>
                            <Table.Th ta="right">BTC Bench</Table.Th>
                            <Table.Th ta="right">Expectancy R</Table.Th>
                            <Table.Th ta="right">Max DD</Table.Th>
                            <Table.Th ta="center">Beat BTC</Table.Th>
                          </Table.Tr>
                        </Table.Thead>
                        <Table.Tbody>
                          {valResult.walk_forward.folds.map((fold) => (
                            <Table.Tr key={fold.fold_index}>
                              <Table.Td fw={600}>#{fold.fold_index}</Table.Td>
                              <Table.Td>
                                {formatWindow(fold.oos_start, fold.oos_end)}
                              </Table.Td>
                              <Table.Td ta="right" className="num">
                                {fold.trades}
                              </Table.Td>
                              <Table.Td ta="right" className="num">
                                {formatSignedPct(fold.return_pct)}
                              </Table.Td>
                              <Table.Td ta="right" className="num">
                                {formatSignedPct(fold.benchmark_return_pct)}
                              </Table.Td>
                              <Table.Td ta="right" className="num">
                                {formatSignedR(fold.expectancy_r)}
                              </Table.Td>
                              <Table.Td ta="right" className="num">
                                {formatPct(fold.max_drawdown_pct, 2)}
                              </Table.Td>
                              <Table.Td ta="center">
                                <Badge
                                  size="sm"
                                  variant="light"
                                  color={fold.beats_benchmark ? "teal" : "gray"}
                                >
                                  {fold.beats_benchmark ? "Yes" : "No"}
                                </Badge>
                              </Table.Td>
                            </Table.Tr>
                          ))}
                        </Table.Tbody>
                      </Table>
                    </Table.ScrollContainer>
                  </Stack>

                  <Stack gap="xs">
                    <Text size="sm" fw={600}>
                      Red-Team Stress Scenarios
                    </Text>
                    <Table.ScrollContainer minWidth={720}>
                      <Table striped highlightOnHover verticalSpacing="xs">
                        <Table.Thead>
                          <Table.Tr>
                            <Table.Th>Scenario</Table.Th>
                            <Table.Th ta="right">Taker Fee</Table.Th>
                            <Table.Th ta="right">Slippage</Table.Th>
                            <Table.Th ta="right">Funding ×</Table.Th>
                            <Table.Th ta="right">Net PnL</Table.Th>
                            <Table.Th ta="right">Return</Table.Th>
                            <Table.Th ta="right">Max DD</Table.Th>
                            <Table.Th ta="center">Survives</Table.Th>
                          </Table.Tr>
                        </Table.Thead>
                        <Table.Tbody>
                          {valResult.stress_scenarios.map((scenario) => (
                            <Table.Tr key={scenario.name}>
                              <Table.Td fw={600}>
                                {scenario.label || scenario.name}
                              </Table.Td>
                              <Table.Td ta="right" className="num">
                                {scenario.taker_fee_bps} bps
                              </Table.Td>
                              <Table.Td ta="right" className="num">
                                {scenario.slippage_bps} bps
                              </Table.Td>
                              <Table.Td ta="right" className="num">
                                {scenario.adverse_funding_multiplier}×
                              </Table.Td>
                              <Table.Td ta="right" className="num">
                                {formatUsd(scenario.net_pnl, true)}
                              </Table.Td>
                              <Table.Td ta="right" className="num">
                                {formatSignedPct(scenario.return_pct)}
                              </Table.Td>
                              <Table.Td ta="right" className="num">
                                {formatPct(scenario.max_drawdown_pct, 2)}
                              </Table.Td>
                              <Table.Td ta="center">
                                <Badge
                                  size="sm"
                                  variant="light"
                                  color={scenario.survives ? "teal" : "red"}
                                >
                                  {scenario.survives ? "PASS" : "FAIL"}
                                </Badge>
                              </Table.Td>
                            </Table.Tr>
                          ))}
                        </Table.Tbody>
                      </Table>
                    </Table.ScrollContainer>
                  </Stack>

                  <Stack gap="xs" data-testid="crypto-random-entry-benchmark">
                    <Group justify="space-between" wrap="wrap" gap="xs">
                      <Group gap="xs" wrap="wrap" align="center">
                        <Text size="sm" fw={600}>
                          Random-Entry Benchmark
                        </Text>
                        <Text size="xs" c="dimmed">
                          {valResult.random_entry.trials} trials
                        </Text>
                      </Group>
                      <Group gap="xs" wrap="wrap">
                        <Badge
                          size="sm"
                          variant="light"
                          color={
                            valResult.random_entry.beats_random_median
                              ? "teal"
                              : "red"
                          }
                        >
                          {valResult.random_entry.beats_random_median
                            ? "Beats random median"
                            : "Below random median"}
                        </Badge>
                        <Badge
                          size="sm"
                          variant="light"
                          color={
                            valResult.random_entry.beats_random_p90
                              ? "teal"
                              : "gray"
                          }
                        >
                          {valResult.random_entry.beats_random_p90
                            ? "Beats random p90"
                            : "Below random p90"}
                        </Badge>
                      </Group>
                    </Group>
                    <SimpleGrid cols={{ base: 2, sm: 3, lg: 5 }} spacing="md">
                      <Stat
                        label="Strategy Return"
                        value={formatSignedPct(
                          valResult.random_entry.strategy_return_pct,
                        )}
                      />
                      <Stat
                        label="Random Median Return"
                        value={formatSignedPct(
                          valResult.random_entry.random_median_return_pct,
                        )}
                      />
                      <Stat
                        label="Random p90 Return"
                        value={formatSignedPct(
                          valResult.random_entry.random_p90_return_pct,
                        )}
                      />
                      <Stat
                        label="Strategy Expectancy"
                        value={formatSignedR(
                          valResult.random_entry.strategy_expectancy_r,
                        )}
                      />
                      <Stat
                        label="Random Median Exp."
                        value={formatSignedR(
                          valResult.random_entry.random_median_expectancy_r,
                        )}
                      />
                    </SimpleGrid>
                  </Stack>

                  <Stack gap="xs" data-testid="crypto-ablation-study">
                    <Text size="sm" fw={600}>
                      Filter Ablation Study
                    </Text>
                    {valResult.ablation.length === 0 ? (
                      <Text size="xs" c="dimmed">
                        No entry filters configured on this strategy to ablate.
                      </Text>
                    ) : (
                      <Table.ScrollContainer minWidth={720}>
                        <Table striped highlightOnHover verticalSpacing="xs">
                          <Table.Thead>
                            <Table.Tr>
                              <Table.Th>Filter</Table.Th>
                              <Table.Th ta="right">Full return</Table.Th>
                              <Table.Th ta="right">Without</Table.Th>
                              <Table.Th ta="right">Delta</Table.Th>
                              <Table.Th ta="center">Verdict</Table.Th>
                              <Table.Th>Reason</Table.Th>
                            </Table.Tr>
                          </Table.Thead>
                          <Table.Tbody>
                            {valResult.ablation.map((item, idx) => (
                              <Table.Tr key={`${item.block_name}-${idx}`}>
                                <Table.Td fw={600}>{item.block_name}</Table.Td>
                                <Table.Td ta="right" className="num">
                                  {formatSignedPct(item.full_return_pct)}
                                </Table.Td>
                                <Table.Td ta="right" className="num">
                                  {formatSignedPct(item.without_return_pct)}
                                </Table.Td>
                                <Table.Td ta="right" className="num">
                                  {formatSignedPct(item.delta_return_pct)}
                                </Table.Td>
                                <Table.Td ta="center">
                                  <Badge
                                    size="sm"
                                    variant="light"
                                    color={item.helped ? "teal" : "gray"}
                                  >
                                    {item.helped
                                      ? "Helped"
                                      : "No edge / display only"}
                                  </Badge>
                                </Table.Td>
                                <Table.Td>{item.reason}</Table.Td>
                              </Table.Tr>
                            ))}
                          </Table.Tbody>
                        </Table>
                      </Table.ScrollContainer>
                    )}
                  </Stack>
                </Stack>
              )}
            </Stack>
          </Tabs.Panel>
        </Tabs>
      </Stack>
    </Card>
  );
}
