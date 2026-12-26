import {
  Alert,
  Badge,
  Button,
  Card,
  Group,
  NumberInput,
  Progress,
  SegmentedControl,
  SimpleGrid,
  Stack,
  Stepper,
  Text,
  TextInput,
  Title,
} from "@mantine/core";
import { notifications } from "@mantine/notifications";
import {
  IconArrowLeft,
  IconArrowRight,
  IconCheck,
  IconDownload,
  IconSparkles,
} from "@tabler/icons-react";
import { useState } from "react";
import { useNavigate, useOutletContext } from "react-router-dom";
import { api } from "../api/client";
import type { RiskPreview } from "../api/types";
import { isJobActive } from "../components/ActivityMonitor";
import { RealityCheckCard } from "../components/RealityCheckCard";
import type { ShellContext } from "../components/Shell";
import { strategyMeta, timeframeWords } from "../lib/plainEnglish";
import { usePreferences } from "../lib/preferences";
import {
  RISK_PRESETS,
  dollarsFromPct,
  formatDollars,
  formatPct,
  matchPreset,
  parseBalance,
  presetChanges,
  type RiskPreset,
} from "../lib/riskMath";
import { useSession } from "../lib/session";
import { useApi } from "../lib/useApi";

const QUICK_BALANCES = [100, 500, 1000, 10000];

export function GetStartedPage() {
  const navigate = useNavigate();
  const { active: hasSession } = useSession();
  const { riskSettings, reloadRisk, mode } = useOutletContext<ShellContext>();
  const { prefs, save: savePrefs } = usePreferences();

  const [step, setStep] = useState(0);
  const [balanceInput, setBalanceInput] = useState<string | number>(
    parseBalance(prefs.account_balance),
  );
  const [modeChoice, setModeChoice] = useState<"demo" | "live">("demo");
  const [selectedPreset, setSelectedPreset] = useState<RiskPreset["id"]>(() =>
    riskSettings?.valid
      ? matchPreset(riskSettings.fields) === "custom"
        ? "very_careful"
        : (matchPreset(riskSettings.fields) as RiskPreset["id"])
      : "very_careful",
  );
  const [preview, setPreview] = useState<RiskPreview | null>(null);
  const [confirmWord, setConfirmWord] = useState("");
  const [savingRisk, setSavingRisk] = useState(false);
  const [riskError, setRiskError] = useState<string | null>(null);

  const [downloadJobId, setDownloadJobId] = useState<string | null>(null);
  const [busyAction, setBusyAction] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);

  const dataStatus = useApi(() => api.dataStatus("EURUSD"), "wizard-eurusd");
  const jobsApi = useApi(
    () => api.jobs(5),
    `wizard-jobs:${downloadJobId ?? "none"}`,
    (jobs) => (jobs.some(isJobActive) ? 2000 : null),
  );
  const strategiesApi = useApi(api.strategies, "wizard-strategies");

  const balance = parseBalance(balanceInput);
  const activePreset = RISK_PRESETS.find((p) => p.id === selectedPreset) ??
    RISK_PRESETS[0] ?? {
      id: "very_careful" as const,
      name: "Very careful",
      tagline: "",
      perTradePct: 1,
      dailyPct: 3,
      weeklyPct: 5,
      maxDrawdownPct: 10,
      maxRiskPct: 1.5,
    };
  const hasData =
    dataStatus.state.status === "ready" &&
    dataStatus.state.data.timeframes.some((t) => t.bars > 0);
  const runningDownload =
    jobsApi.state.status === "ready"
      ? jobsApi.state.data.find(
          (j) => j.kind === "data_fetch" && isJobActive(j),
        )
      : undefined;

  const starterStrategy =
    strategiesApi.state.status === "ready"
      ? (strategiesApi.state.data.strategies.find(
          (s) => s.name === "london_breakout" && s.ok,
        ) ?? strategiesApi.state.data.strategies.find((s) => s.ok))
      : undefined;

  const saveAccountStep = async () => {
    setActionError(null);
    try {
      await savePrefs({
        account_balance: String(balance),
        account_path: "demo",
      });
      setStep(1);
    } catch (e) {
      setActionError(e instanceof Error ? e.message : String(e));
    }
  };

  const applyPresetStep = async () => {
    setRiskError(null);
    if (!riskSettings?.valid || !hasSession) {
      setStep(2);
      return;
    }
    const changes = presetChanges(activePreset, riskSettings.fields);
    if (Object.keys(changes).length === 0) {
      setStep(2);
      return;
    }
    setSavingRisk(true);
    try {
      const p = await api.previewRisk(changes);
      setPreview(p);
      setConfirmWord("");
    } catch (e) {
      setRiskError(e instanceof Error ? e.message : String(e));
    } finally {
      setSavingRisk(false);
    }
  };

  const confirmPresetSave = async () => {
    if (!preview || !riskSettings?.valid) return;
    setSavingRisk(true);
    setRiskError(null);
    try {
      const changes = presetChanges(activePreset, riskSettings.fields);
      await api.saveRisk(changes, confirmWord);
      reloadRisk();
      setPreview(null);
      setConfirmWord("");
      notifications.show({
        color: "teal",
        title: "Limits saved",
        message: `Using ${activePreset.name} limits for ${formatDollars(balance)}.`,
      });
      setStep(2);
    } catch (e) {
      setRiskError(e instanceof Error ? e.message : String(e));
    } finally {
      setSavingRisk(false);
    }
  };

  const startDownload = async () => {
    setBusyAction(true);
    setActionError(null);
    try {
      const end = new Date();
      end.setUTCDate(end.getUTCDate() - 1);
      const start = new Date(end);
      start.setUTCMonth(start.getUTCMonth() - 3);
      const job = await api.startJob({
        kind: "data_fetch",
        params: {
          symbol: "EURUSD",
          start: start.toISOString().slice(0, 10),
          end: end.toISOString().slice(0, 10),
        },
      });
      setDownloadJobId(job.id);
      notifications.show({
        color: "indigo",
        title: "Downloading EUR/USD",
        message: "You can continue to the next step while it finishes.",
      });
    } catch (e) {
      setActionError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusyAction(false);
    }
  };

  const testStarterStrategy = async () => {
    if (!starterStrategy) return;
    setBusyAction(true);
    setActionError(null);
    try {
      await api.startJob({
        kind: "backtest",
        params: {
          spec: starterStrategy.path,
          baselines: false,
          pair: starterStrategy.pairs[0] ?? "EURUSD",
        },
      });
      await savePrefs({
        account_balance: String(balance),
        wizard_completed: true,
      });
      notifications.show({
        color: "indigo",
        title: "Testing starter strategy",
        message: `${strategyMeta(starterStrategy.name).title} is running now.`,
      });
      void navigate("/results?tab=activity");
    } catch (e) {
      setActionError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusyAction(false);
    }
  };

  return (
    <Stack gap="lg" maw={820} mx="auto">
      <Stack gap={4}>
        <Title order={2}>Get started</Title>
        <Text c="dimmed" size="sm">
          Four short steps to set up your trading desk. You can re-run this
          guide anytime from Home.
        </Text>
      </Stack>

      <Stepper active={step} onStepClick={setStep} allowNextStepsSelect={false}>
        <Stepper.Step label="Your account" description="Balance & mode" />
        <Stepper.Step label="How careful?" description="Dollar limits" />
        <Stepper.Step label="Market data" description="Price history" />
        <Stepper.Step label="Try a strategy" description="First test" />
      </Stepper>

      {actionError && (
        <Alert color="red" variant="light" role="alert">
          {actionError}
        </Alert>
      )}

      {/* Step 1: Account */}
      {step === 0 && (
        <Card>
          <Stack gap="lg">
            <Stack gap={4}>
              <Title order={3}>How much money is this account?</Title>
              <Text size="sm" c="dimmed">
                We use this balance to show every safety limit in dollars. It
                does not move any real money.
              </Text>
            </Stack>

            <NumberInput
              label="Account balance (USD)"
              prefix="$"
              value={balanceInput}
              min={1}
              max={100000000}
              thousandSeparator=","
              size="md"
              onChange={(v) => {
                setBalanceInput(v === "" ? 100 : v);
              }}
            />

            <Group gap="xs">
              {QUICK_BALANCES.map((amt) => (
                <Button
                  key={amt}
                  size="xs"
                  variant={balance === amt ? "filled" : "light"}
                  onClick={() => {
                    setBalanceInput(amt);
                  }}
                >
                  {formatDollars(amt)}
                </Button>
              ))}
            </Group>

            {mode === "live" ? (
              <Stack gap="xs">
                <Text size="sm" fw={500}>
                  Real money
                </Text>
                <Text size="xs" c="dimmed">
                  This desk is in Live mode. That is set by hand in the safety
                  settings file and cannot be changed here.
                </Text>
              </Stack>
            ) : (
              <Stack gap="xs">
                <Text size="sm" fw={500}>
                  Demo or real money?
                </Text>
                <SegmentedControl
                  value={modeChoice}
                  onChange={(v) => {
                    setModeChoice(v === "live" ? "live" : "demo");
                  }}
                  data={[
                    {
                      label: "Demo (recommended — practice money)",
                      value: "demo",
                    },
                    {
                      label: "Real money (available later)",
                      value: "live",
                      disabled: true,
                    },
                  ]}
                />
                <Text size="xs" c="dimmed">
                  Demo mode is always on by default so you can test safely. Real
                  money waits for broker setup.
                </Text>
              </Stack>
            )}

            <Group justify="flex-end">
              <Button
                size="md"
                rightSection={<IconArrowRight size={18} />}
                onClick={() => {
                  void saveAccountStep();
                }}
              >
                Continue
              </Button>
            </Group>
          </Stack>
        </Card>
      )}

      {/* Step 2: How careful? */}
      {step === 1 && (
        <Card>
          <Stack gap="lg">
            <Stack gap={4}>
              <Title order={3}>How careful do you want to be?</Title>
              <Text size="sm" c="dimmed">
                Limits shown in dollars for your {formatDollars(balance)}{" "}
                account.
              </Text>
            </Stack>

            <SimpleGrid cols={{ base: 1, sm: 3 }} spacing="md">
              {RISK_PRESETS.map((preset) => {
                const selected = selectedPreset === preset.id;
                return (
                  <Card
                    key={preset.id}
                    style={{
                      cursor: "pointer",
                      borderColor: selected
                        ? "var(--mantine-color-indigo-6)"
                        : undefined,
                      borderWidth: selected ? 2 : 1,
                    }}
                    onClick={() => {
                      setSelectedPreset(preset.id);
                      setPreview(null);
                    }}
                  >
                    <Stack gap="xs">
                      <Group justify="space-between">
                        <Text fw={600}>{preset.name}</Text>
                        {preset.id === "very_careful" && (
                          <Badge size="xs" variant="light" color="teal">
                            Safe default
                          </Badge>
                        )}
                      </Group>
                      <Text size="xs" c="dimmed">
                        {preset.tagline}
                      </Text>
                      <Stack gap={2} mt="xs">
                        <Text size="sm">
                          Per trade:{" "}
                          <strong>
                            {formatDollars(
                              dollarsFromPct(balance, preset.perTradePct),
                              { exact: true },
                            )}
                          </strong>{" "}
                          <Text span size="xs" c="dimmed">
                            ({formatPct(preset.perTradePct)})
                          </Text>
                        </Text>
                        <Text size="sm">
                          Per day:{" "}
                          <strong>
                            {formatDollars(
                              dollarsFromPct(balance, preset.dailyPct),
                              { exact: true },
                            )}
                          </strong>
                        </Text>
                        <Text size="sm">
                          Per week:{" "}
                          <strong>
                            {formatDollars(
                              dollarsFromPct(balance, preset.weeklyPct),
                              { exact: true },
                            )}
                          </strong>
                        </Text>
                        <Text size="sm">
                          Stop at:{" "}
                          <strong>
                            {formatDollars(
                              dollarsFromPct(balance, preset.maxDrawdownPct),
                              { exact: true },
                            )}
                          </strong>{" "}
                          down
                        </Text>
                      </Stack>
                    </Stack>
                  </Card>
                );
              })}
            </SimpleGrid>

            <RealityCheckCard
              balance={balance}
              riskPct={activePreset.perTradePct}
              compact
              mode={mode}
            />

            {riskError && (
              <Alert color="red" variant="light" role="alert">
                {riskError}
              </Alert>
            )}

            {preview && (
              <Alert
                color={preview.increases_risk ? "yellow" : "indigo"}
                variant="light"
                title="Confirm your new limits"
              >
                <Stack gap="xs">
                  <Text size="sm">
                    {preview.increases_risk
                      ? "These limits allow larger losses than before."
                      : "These limits are as safe as or safer than before."}
                  </Text>
                  <TextInput
                    label={`Type ${preview.required_confirmation} to save these limits`}
                    value={confirmWord}
                    onChange={(e) => {
                      setConfirmWord(e.target.value);
                    }}
                  />
                  <Group>
                    <Button
                      loading={savingRisk}
                      disabled={confirmWord !== preview.required_confirmation}
                      color={preview.increases_risk ? "red" : "indigo"}
                      onClick={() => {
                        void confirmPresetSave();
                      }}
                    >
                      Save limits
                    </Button>
                    <Button
                      variant="subtle"
                      onClick={() => {
                        setPreview(null);
                      }}
                    >
                      Cancel
                    </Button>
                  </Group>
                </Stack>
              </Alert>
            )}

            <Group justify="space-between">
              <Button
                variant="subtle"
                leftSection={<IconArrowLeft size={16} />}
                onClick={() => {
                  setStep(0);
                }}
              >
                Back
              </Button>
              <Group>
                <Button
                  variant="light"
                  onClick={() => {
                    setStep(2);
                  }}
                >
                  Keep current limits
                </Button>
                <Button
                  size="md"
                  loading={savingRisk}
                  rightSection={<IconArrowRight size={18} />}
                  onClick={() => {
                    void applyPresetStep();
                  }}
                >
                  Use {activePreset.name}
                </Button>
              </Group>
            </Group>
          </Stack>
        </Card>
      )}

      {/* Step 3: Market data */}
      {step === 2 && (
        <Card>
          <Stack gap="lg">
            <Stack gap={4}>
              <Title order={3}>Download price history</Title>
              <Text size="sm" c="dimmed">
                Strategies need past EUR/USD prices to test on. Downloading 3
                months takes about a minute.
              </Text>
            </Stack>

            {hasData ? (
              <Alert
                color="teal"
                variant="light"
                icon={<IconCheck size={18} />}
                title="EUR/USD data is ready"
              >
                You already have price history stored. You can update it anytime
                from Market data.
              </Alert>
            ) : (
              <Alert
                color="indigo"
                variant="light"
                title="No EUR/USD price history yet"
              >
                Click Download to fetch the last 3 months of EUR/USD prices.
              </Alert>
            )}

            {runningDownload && (
              <Stack gap="xs">
                <Text size="sm" fw={500}>
                  Downloading EUR/USD…
                </Text>
                <Progress
                  value={
                    runningDownload.progress !== null &&
                    runningDownload.progress !== undefined
                      ? runningDownload.progress * 100
                      : 100
                  }
                  animated
                  size="lg"
                />
              </Stack>
            )}

            <Group justify="space-between">
              <Button
                variant="subtle"
                leftSection={<IconArrowLeft size={16} />}
                onClick={() => {
                  setStep(1);
                }}
              >
                Back
              </Button>
              <Group>
                <Button
                  variant={hasData ? "light" : "filled"}
                  size="md"
                  leftSection={<IconDownload size={18} />}
                  loading={busyAction}
                  disabled={!hasSession || Boolean(runningDownload)}
                  onClick={() => {
                    void startDownload();
                  }}
                >
                  Download
                </Button>
                <Button
                  variant={hasData ? "filled" : "light"}
                  size="md"
                  rightSection={<IconArrowRight size={18} />}
                  onClick={() => {
                    setStep(3);
                  }}
                >
                  Continue
                </Button>
              </Group>
            </Group>
          </Stack>
        </Card>
      )}

      {/* Step 4: Try a strategy */}
      {step === 3 && (
        <Card>
          <Stack gap="lg">
            <Stack gap={4}>
              <Title order={3}>Try your first strategy</Title>
              <Text size="sm" c="dimmed">
                We recommend starting with a simple, well-known baseline so you
                can see how results look.
              </Text>
            </Stack>

            {starterStrategy ? (
              <Card bg="var(--mantine-color-default-hover)">
                <Stack gap="xs">
                  <Group justify="space-between">
                    <Title order={4}>
                      {strategyMeta(starterStrategy.name).title}
                    </Title>
                    <Badge color="indigo" variant="light">
                      Recommended starter
                    </Badge>
                  </Group>
                  <Text size="sm">
                    {strategyMeta(starterStrategy.name).idea}
                  </Text>
                  <Text size="xs" c="dimmed">
                    EUR/USD · {timeframeWords(starterStrategy.timeframe)}
                  </Text>
                </Stack>
              </Card>
            ) : (
              <Alert color="yellow" variant="light">
                No starter strategy is ready yet. Check the Strategies page for
                details.
              </Alert>
            )}

            <Group justify="space-between">
              <Button
                variant="subtle"
                leftSection={<IconArrowLeft size={16} />}
                onClick={() => {
                  setStep(2);
                }}
              >
                Back
              </Button>
              <Group>
                <Button
                  variant="light"
                  onClick={() => {
                    void savePrefs({ wizard_completed: true }).then(() =>
                      navigate("/"),
                    );
                  }}
                >
                  Go to Home
                </Button>
                <Button
                  size="md"
                  leftSection={<IconSparkles size={18} />}
                  loading={busyAction}
                  disabled={!hasSession || !starterStrategy}
                  onClick={() => {
                    void testStarterStrategy();
                  }}
                >
                  Test it
                </Button>
              </Group>
            </Group>
          </Stack>
        </Card>
      )}
    </Stack>
  );
}
