import {
  Accordion,
  Alert,
  Badge,
  Button,
  Card,
  Checkbox,
  Divider,
  Group,
  NumberInput,
  Paper,
  SegmentedControl,
  SimpleGrid,
  Slider,
  Stack,
  Switch,
  Text,
  Title,
} from "@mantine/core";
import { notifications } from "@mantine/notifications";
import { IconCheck, IconLock, IconSettings } from "@tabler/icons-react";
import { useState } from "react";
import { useOutletContext } from "react-router-dom";
import { api } from "@/api/client";
import type { RiskChanges, RiskPreview } from "@/api/types";
import { HelpTip } from "@/components/HelpTip";
import { RealityCheckCard } from "@/components/RealityCheckCard";
import type { ShellContext } from "@/components/Shell";
import { ErrorNote, Loading } from "@/components/States";
import { GLOSSARY, pairLabel } from "@/lib/plainEnglish";
import { usePreferences } from "@/lib/preferences";
import {
  RISK_PRESETS,
  dollarsFromPct,
  formatDollars,
  formatDollarsAndPct,
  formatPct,
  matchPreset,
  parseBalance,
  presetChanges,
  readNumericField,
} from "@/lib/riskMath";
import { SessionNotice, useSession } from "@/lib/session";
import { useApi } from "@/lib/useApi";
import { readPairs, readChoice } from "./moneyRisk/helpers";
import { ChangeModal } from "./moneyRisk/ChangeModal";
import { HistorySection } from "./moneyRisk/HistorySection";

export function MoneyRiskPage() {
  const { active: hasSession } = useSession();
  const { reloadRisk, mode } = useOutletContext<ShellContext>();
  const { prefs, balance, save: savePrefs } = usePreferences();

  const [version, setVersion] = useState(0);
  const { state } = useApi(api.riskSettings, `risk-page:${version}`);
  const [balanceDraft, setBalanceDraft] = useState<string | number>(balance);
  const [savingBalance, setSavingBalance] = useState(false);

  const [pendingChanges, setPendingChanges] = useState<RiskChanges | null>(
    null,
  );
  const [preview, setPreview] = useState<RiskPreview | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Advanced draft values initialized lazily when fields load
  const [advPairs, setAdvPairs] = useState<string[] | null>(null);
  const [advOpenTrades, setAdvOpenTrades] = useState<number | null>(null);
  const [advCurrencyPct, setAdvCurrencyPct] = useState<number | null>(null);
  const [advNewsImpact, setAdvNewsImpact] = useState<string | null>(null);
  const [advNewsBefore, setAdvNewsBefore] = useState<number | null>(null);
  const [advNewsAfter, setAdvNewsAfter] = useState<number | null>(null);
  const [advLeverageOn, setAdvLeverageOn] = useState<boolean | null>(null);
  const [advLeverageCap, setAdvLeverageCap] = useState<number | null>(null);
  const [advShockMult, setAdvShockMult] = useState<number | null>(null);

  const effectiveBalance = parseBalance(balanceDraft);

  const saveBalance = async () => {
    setSavingBalance(true);
    try {
      await savePrefs({ account_balance: String(effectiveBalance) });
      notifications.show({
        color: "teal",
        title: "Account balance updated",
        message: `All dollar limits now scale to ${formatDollars(effectiveBalance)}.`,
      });
    } catch (e) {
      notifications.show({
        color: "red",
        title: "Could not save balance",
        message: e instanceof Error ? e.message : String(e),
      });
    } finally {
      setSavingBalance(false);
    }
  };

  const requestPreview = async (changes: RiskChanges) => {
    if (Object.keys(changes).length === 0) return;
    setBusy(true);
    setError(null);
    try {
      const p = await api.previewRisk(changes);
      setPendingChanges(changes);
      setPreview(p);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  const confirmSave = async (confirmation: string) => {
    if (!pendingChanges) return;
    setBusy(true);
    setError(null);
    try {
      await api.saveRisk(pendingChanges, confirmation);
      setPreview(null);
      setPendingChanges(null);
      setAdvPairs(null);
      setAdvOpenTrades(null);
      setAdvCurrencyPct(null);
      setAdvNewsImpact(null);
      setAdvNewsBefore(null);
      setAdvNewsAfter(null);
      setAdvLeverageOn(null);
      setAdvLeverageCap(null);
      setAdvShockMult(null);
      setVersion((n) => n + 1);
      reloadRisk();
      notifications.show({
        color: "teal",
        icon: <IconCheck size={16} />,
        title: "Limits saved",
        message: "A backup of your previous settings was saved automatically.",
      });
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Stack gap="lg">
      <Stack gap={4}>
        <Title order={2}>My money &amp; risk</Title>
        <Text c="dimmed" size="sm">
          Choose how much you are willing to lose, shown in dollars first.
          Lowering risk is quick; raising it always shows before and after and
          asks you to confirm.
        </Text>
      </Stack>

      <SessionNotice />

      {/* Planning balance */}
      <Card>
        <Group justify="space-between" align="flex-end" wrap="wrap" gap="md">
          <NumberInput
            label="Account balance for dollar limits"
            description="Used to convert your percentage safety limits into exact dollar amounts."
            prefix="$"
            thousandSeparator=","
            min={1}
            max={100000000}
            value={balanceDraft}
            w={260}
            onChange={(v) => {
              setBalanceDraft(v === "" ? balance : v);
            }}
          />
          <Group gap="xs">
            <Button
              variant="light"
              loading={savingBalance}
              disabled={
                !hasSession ||
                String(effectiveBalance) === prefs.account_balance
              }
              onClick={() => {
                void saveBalance();
              }}
            >
              Update balance
            </Button>
          </Group>
        </Group>
      </Card>

      {state.status === "loading" && <Loading />}
      {state.status === "error" && <ErrorNote message={state.message} />}
      {state.status === "ready" && !state.data.valid && (
        <ErrorNote
          message={state.data.error ?? "The safety settings file is invalid."}
          hint="Fix the formatting in config/risk.yaml before making changes here."
        />
      )}

      {state.status === "ready" &&
        state.data.valid &&
        (() => {
          const fields = state.data.fields;
          const currentPreset = matchPreset(fields);
          const perTradePct =
            readNumericField(fields, "per_trade.risk_pct") ?? 0.5;
          const dailyPct =
            readNumericField(fields, "loss_limits.daily_pct") ?? 2;
          const weeklyPct =
            readNumericField(fields, "loss_limits.weekly_pct") ?? 5;
          const ddPct =
            readNumericField(fields, "loss_limits.max_drawdown_pct") ?? 10;
          const curPairs = readPairs(fields);
          const curOpenTrades =
            readNumericField(fields, "exposure.max_open_trades") ?? 3;
          const curCurrencyPct =
            readNumericField(fields, "exposure.max_risk_per_currency_pct") ??
            1.5;
          const curNewsImpact = readChoice(
            fields,
            "news_blackout.impact",
            "medium",
          );
          const curNewsBefore =
            readNumericField(fields, "news_blackout.minutes_before") ?? 30;
          const curNewsAfter =
            readNumericField(fields, "news_blackout.minutes_after") ?? 30;
          const curLeverage = readNumericField(fields, "leverage.max_leverage");
          const curShockMult =
            readNumericField(fields, "shock.elevated_size_multiplier") ?? 0.5;

          const pairsVal = advPairs ?? curPairs;
          const openTradesVal = advOpenTrades ?? curOpenTrades;
          const currencyPctVal = advCurrencyPct ?? curCurrencyPct;
          const newsImpactVal = advNewsImpact ?? curNewsImpact;
          const newsBeforeVal = advNewsBefore ?? curNewsBefore;
          const newsAfterVal = advNewsAfter ?? curNewsAfter;
          const leverageOnVal = advLeverageOn ?? curLeverage !== null;
          const leverageCapVal = advLeverageCap ?? curLeverage ?? 30;
          const shockMultVal = advShockMult ?? curShockMult;

          const advChanges: RiskChanges = {};
          if (
            advPairs !== null &&
            [...advPairs].sort().join() !== [...curPairs].sort().join()
          ) {
            advChanges["allowed_pairs"] = advPairs;
          }
          if (advOpenTrades !== null && advOpenTrades !== curOpenTrades) {
            advChanges["exposure.max_open_trades"] = advOpenTrades;
          }
          if (advCurrencyPct !== null && advCurrencyPct !== curCurrencyPct) {
            advChanges["exposure.max_risk_per_currency_pct"] =
              String(advCurrencyPct);
          }
          if (advNewsImpact !== null && advNewsImpact !== curNewsImpact) {
            advChanges["news_blackout.impact"] = advNewsImpact;
          }
          if (advNewsBefore !== null && advNewsBefore !== curNewsBefore) {
            advChanges["news_blackout.minutes_before"] = advNewsBefore;
          }
          if (advNewsAfter !== null && advNewsAfter !== curNewsAfter) {
            advChanges["news_blackout.minutes_after"] = advNewsAfter;
          }
          if (advLeverageOn !== null || advLeverageCap !== null) {
            const nextLev = leverageOnVal ? leverageCapVal : null;
            if (nextLev !== curLeverage)
              advChanges["leverage.max_leverage"] = nextLev;
          }
          if (advShockMult !== null && advShockMult !== curShockMult) {
            advChanges["shock.elevated_size_multiplier"] = String(advShockMult);
          }

          return (
            <>
              {/* Current summary sentence */}
              <Paper
                withBorder
                p="lg"
                radius="md"
                bg="var(--mantine-color-default-hover)"
              >
                <Stack gap="xs">
                  <Group justify="space-between" wrap="wrap">
                    <Text size="sm" fw={600} c="dimmed">
                      Your current limits on {formatDollars(effectiveBalance)}
                    </Text>
                    <Badge
                      variant="light"
                      color={curLeverage === null ? "yellow" : "teal"}
                    >
                      {curLeverage === null
                        ? "Trading turned off"
                        : `Trading on (${curLeverage}x cap)`}
                    </Badge>
                  </Group>
                  <Text size="lg" fw={500} lh={1.5}>
                    I can lose at most{" "}
                    <strong>
                      {formatDollars(
                        dollarsFromPct(effectiveBalance, perTradePct),
                        { exact: true },
                      )}
                    </strong>{" "}
                    on one trade ·{" "}
                    <strong>
                      {formatDollars(
                        dollarsFromPct(effectiveBalance, dailyPct),
                        { exact: true },
                      )}
                    </strong>{" "}
                    in a day ·{" "}
                    <strong>
                      {formatDollars(
                        dollarsFromPct(effectiveBalance, weeklyPct),
                        { exact: true },
                      )}
                    </strong>{" "}
                    in a week · if I&apos;m down{" "}
                    <strong>
                      {formatDollars(dollarsFromPct(effectiveBalance, ddPct), {
                        exact: true,
                      })}
                    </strong>{" "}
                    from my best, stop everything.
                  </Text>
                  <Text size="xs" c="dimmed">
                    Percentages: {formatPct(perTradePct)} per trade ·{" "}
                    {formatPct(dailyPct)} per day · {formatPct(weeklyPct)} per
                    week · {formatPct(ddPct)} total stop.
                  </Text>
                </Stack>
              </Paper>

              {/* Quick presets */}
              <Stack gap="sm">
                <Title order={4}>Choose a preset</Title>
                <SimpleGrid cols={{ base: 1, md: 3 }} spacing="md">
                  {RISK_PRESETS.map((preset) => {
                    const active = currentPreset === preset.id;
                    return (
                      <Card
                        key={preset.id}
                        style={{
                          borderColor: active
                            ? "var(--mantine-color-indigo-6)"
                            : undefined,
                          borderWidth: active ? 2 : 1,
                        }}
                      >
                        <Stack gap="sm" h="100%" justify="space-between">
                          <Stack gap="xs">
                            <Group justify="space-between">
                              <Title order={4}>{preset.name}</Title>
                              {active && (
                                <Badge
                                  color="teal"
                                  variant="light"
                                  leftSection={<IconCheck size={12} />}
                                >
                                  Active
                                </Badge>
                              )}
                            </Group>
                            <Text size="xs" c="dimmed">
                              {preset.tagline}
                            </Text>
                            <Divider my={4} />
                            <Stack gap={4}>
                              <Group justify="space-between">
                                <Text size="sm" c="dimmed">
                                  Per trade
                                </Text>
                                <Text size="sm" fw={600}>
                                  {formatDollarsAndPct(
                                    effectiveBalance,
                                    preset.perTradePct,
                                  )}
                                </Text>
                              </Group>
                              <Group justify="space-between">
                                <Text size="sm" c="dimmed">
                                  Per day
                                </Text>
                                <Text size="sm" fw={600}>
                                  {formatDollarsAndPct(
                                    effectiveBalance,
                                    preset.dailyPct,
                                  )}
                                </Text>
                              </Group>
                              <Group justify="space-between">
                                <Text size="sm" c="dimmed">
                                  Per week
                                </Text>
                                <Text size="sm" fw={600}>
                                  {formatDollarsAndPct(
                                    effectiveBalance,
                                    preset.weeklyPct,
                                  )}
                                </Text>
                              </Group>
                              <Group justify="space-between">
                                <Text size="sm" c="dimmed">
                                  Stop when down
                                </Text>
                                <Text size="sm" fw={600}>
                                  {formatDollarsAndPct(
                                    effectiveBalance,
                                    preset.maxDrawdownPct,
                                  )}
                                </Text>
                              </Group>
                            </Stack>
                          </Stack>

                          <Button
                            variant={active ? "light" : "filled"}
                            disabled={!hasSession || active || busy}
                            onClick={() => {
                              void requestPreview(
                                presetChanges(preset, fields),
                              );
                            }}
                          >
                            {active ? "Currently active" : `Use ${preset.name}`}
                          </Button>
                        </Stack>
                      </Card>
                    );
                  })}
                </SimpleGrid>
              </Stack>

              {/* Live reality check */}
              <RealityCheckCard
                balance={effectiveBalance}
                riskPct={perTradePct}
                mode={mode}
              />

              {error && !preview && (
                <Alert color="red" variant="light" role="alert">
                  {error}
                </Alert>
              )}

              {/* Advanced sliders */}
              <Accordion variant="contained" radius="md">
                <Accordion.Item value="advanced">
                  <Accordion.Control icon={<IconSettings size={18} />}>
                    Advanced safety controls
                  </Accordion.Control>
                  <Accordion.Panel>
                    <Stack gap="lg" pt="xs">
                      {/* Turning trading on */}
                      <Paper withBorder p="md" radius="md">
                        <Stack gap="sm">
                          <Group justify="space-between">
                            <Group gap={6}>
                              <Text fw={600} size="sm">
                                Turn trading on (leverage cap)
                              </Text>
                              <HelpTip text={GLOSSARY.leverageCap} />
                            </Group>
                            <Switch
                              checked={leverageOnVal}
                              disabled={!hasSession}
                              label={leverageOnVal ? "On" : "Off"}
                              onChange={(e) => {
                                setAdvLeverageOn(e.currentTarget.checked);
                              }}
                            />
                          </Group>
                          {leverageOnVal && (
                            <Stack gap={4}>
                              <Text size="xs" c="dimmed">
                                Maximum leverage cap:{" "}
                                <strong>{leverageCapVal}x</strong>
                              </Text>
                              <Slider
                                min={5}
                                max={100}
                                step={5}
                                value={leverageCapVal}
                                disabled={!hasSession}
                                marks={[
                                  { value: 10, label: "10x" },
                                  { value: 30, label: "30x" },
                                  { value: 50, label: "50x" },
                                  { value: 100, label: "100x" },
                                ]}
                                onChange={setAdvLeverageCap}
                              />
                            </Stack>
                          )}
                        </Stack>
                      </Paper>

                      {/* Open trades */}
                      <Stack gap={4}>
                        <Text size="sm" fw={500}>
                          Trades open at once: <strong>{openTradesVal}</strong>
                        </Text>
                        <Slider
                          min={1}
                          max={10}
                          step={1}
                          value={openTradesVal}
                          disabled={!hasSession}
                          marks={[
                            { value: 1, label: "1" },
                            { value: 3, label: "3" },
                            { value: 5, label: "5" },
                            { value: 10, label: "10" },
                          ]}
                          onChange={setAdvOpenTrades}
                        />
                      </Stack>

                      {/* Currency cap */}
                      <Stack gap={4}>
                        <Group gap={6}>
                          <Text size="sm" fw={500}>
                            Max open risk on one currency:{" "}
                            <strong>
                              {formatDollarsAndPct(
                                effectiveBalance,
                                currencyPctVal,
                              )}
                            </strong>
                          </Text>
                          <HelpTip text={GLOSSARY.currencyCap} />
                        </Group>
                        <Slider
                          min={Math.max(0.5, perTradePct)}
                          max={10}
                          step={0.5}
                          value={currencyPctVal}
                          disabled={!hasSession}
                          onChange={setAdvCurrencyPct}
                        />
                      </Stack>

                      {/* News pause */}
                      <Stack gap="xs">
                        <Group gap={6}>
                          <Text size="sm" fw={500}>
                            News pause
                          </Text>
                          <HelpTip text={GLOSSARY.newsPause} />
                        </Group>
                        <SegmentedControl
                          value={newsImpactVal}
                          disabled={!hasSession}
                          onChange={setAdvNewsImpact}
                          data={[
                            { label: "Pause for all news", value: "low" },
                            { label: "Medium & big news", value: "medium" },
                            { label: "Big news only", value: "high" },
                          ]}
                        />
                        <SimpleGrid
                          cols={{ base: 1, sm: 2 }}
                          spacing="md"
                          mt="xs"
                        >
                          <Stack gap={4}>
                            <Text size="xs" c="dimmed">
                              Pause before:{" "}
                              <strong>{newsBeforeVal} minutes</strong>
                            </Text>
                            <Slider
                              min={0}
                              max={120}
                              step={5}
                              value={newsBeforeVal}
                              disabled={!hasSession}
                              onChange={setAdvNewsBefore}
                            />
                          </Stack>
                          <Stack gap={4}>
                            <Text size="xs" c="dimmed">
                              Pause after:{" "}
                              <strong>{newsAfterVal} minutes</strong>
                            </Text>
                            <Slider
                              min={0}
                              max={120}
                              step={5}
                              value={newsAfterVal}
                              disabled={!hasSession}
                              onChange={setAdvNewsAfter}
                            />
                          </Stack>
                        </SimpleGrid>
                      </Stack>

                      {/* Shock multiplier */}
                      <Stack gap={4}>
                        <Text size="sm" fw={500}>
                          Trade size during unusual market jumps:{" "}
                          <strong>
                            {Math.round(shockMultVal * 100)}% of normal
                          </strong>
                        </Text>
                        <Slider
                          min={0}
                          max={1}
                          step={0.1}
                          value={shockMultVal}
                          disabled={!hasSession}
                          marks={[
                            { value: 0, label: "Pause" },
                            { value: 0.5, label: "Half" },
                            { value: 1, label: "Full" },
                          ]}
                          onChange={setAdvShockMult}
                        />
                      </Stack>

                      {/* Pairs */}
                      <Checkbox.Group
                        label="Currency pairs allowed"
                        value={pairsVal}
                        onChange={(vals) => {
                          if (vals.length > 0) setAdvPairs(vals);
                        }}
                      >
                        <Group mt="xs">
                          {state.data.available_pairs.map((p) => (
                            <Checkbox
                              key={p}
                              value={p}
                              label={pairLabel(p)}
                              disabled={!hasSession}
                            />
                          ))}
                        </Group>
                      </Checkbox.Group>

                      <Group justify="flex-end">
                        <Button
                          disabled={
                            !hasSession ||
                            Object.keys(advChanges).length === 0 ||
                            busy
                          }
                          loading={busy}
                          onClick={() => {
                            void requestPreview(advChanges);
                          }}
                        >
                          Review advanced changes
                        </Button>
                      </Group>
                    </Stack>
                  </Accordion.Panel>
                </Accordion.Item>
              </Accordion>

              {/* Fixed rules */}
              <Card>
                <Stack gap="xs">
                  <Group gap={6}>
                    <IconLock size={16} />
                    <Text size="sm" fw={600}>
                      Rules that stay locked for your safety
                    </Text>
                  </Group>
                  <Text size="xs" c="dimmed">
                    • Every order must include a stop-loss — this can never be
                    turned off.
                  </Text>
                  <Text size="xs" c="dimmed">
                    • Whether the desk trades real money is set by hand in the
                    safety settings file, never from the dashboard.
                  </Text>
                  <Text size="xs" c="dimmed">
                    • Severe market shocks always block new trades
                    automatically.
                  </Text>
                </Stack>
              </Card>
            </>
          );
        })()}

      <HistorySection version={version} balance={effectiveBalance} />

      {preview && (
        <ChangeModal
          preview={preview}
          balance={effectiveBalance}
          busy={busy}
          error={error}
          onClose={() => {
            setPreview(null);
            setPendingChanges(null);
          }}
          onConfirm={(word) => {
            void confirmSave(word);
          }}
        />
      )}
    </Stack>
  );
}
