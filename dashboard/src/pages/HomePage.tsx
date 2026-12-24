import {
  Badge,
  Button,
  Card,
  Divider,
  Group,
  Progress,
  SimpleGrid,
  Stack,
  Text,
  ThemeIcon,
  Title,
} from "@mantine/core";
import {
  IconArrowRight,
  IconCheck,
  IconCircle,
  IconCompass,
  IconDatabase,
  IconPlayerPlay,
  IconRefresh,
  IconShieldCheck,
  IconSparkles,
  IconWallet,
} from "@tabler/icons-react";
import { useNavigate, useOutletContext } from "react-router-dom";
import { api } from "../api/client";
import type { Job, LimitGauge, ReportSummary } from "../api/types";
import { JOB_PLAIN_NAME } from "../components/ActivityMonitor";
import type { ShellContext } from "../components/Shell";
import { GLOSSARY, pairLabel, shortDateTime, spanWords, strategyMeta } from "../lib/plainEnglish";
import { usePreferences } from "../lib/preferences";
import { dollarsFromPct, formatDollars, readNumericField } from "../lib/riskMath";
import { useApi } from "../lib/useApi";
import { HelpTip } from "../components/HelpTip";

function GaugeCard({
  id,
  title,
  help,
  gauge,
  fallbackLimitDollars,
  remainingMode,
}: {
  id: string;
  title: string;
  help?: string;
  gauge: LimitGauge | null;
  fallbackLimitDollars: number | null;
  remainingMode: "left" | "allowed";
}) {
  const baseline = gauge?.baseline !== null && gauge?.baseline !== undefined ? Number(gauge.baseline) : null;
  const limitPct = gauge?.limit_pct !== null && gauge?.limit_pct !== undefined ? Number(gauge.limit_pct) : null;
  const pnl = gauge?.pnl !== null && gauge?.pnl !== undefined ? Number(gauge.pnl) : null;
  const usedPct = gauge?.used_pct !== null && gauge?.used_pct !== undefined ? Math.min(100, Math.max(0, Number(gauge.used_pct))) : 0;

  const limitDollars = baseline !== null && limitPct !== null ? dollarsFromPct(baseline, limitPct) : fallbackLimitDollars;
  const lossSoFar = pnl !== null && pnl < 0 ? Math.abs(pnl) : 0;
  const leftDollars = limitDollars !== null ? Math.max(0, limitDollars - lossSoFar) : null;

  const color = usedPct >= 80 ? "red" : usedPct >= 50 ? "yellow" : "teal";

  let headline = "Not active yet";
  if (limitDollars !== null && gauge?.used_pct !== null && gauge?.used_pct !== undefined) {
    if (remainingMode === "left") {
      headline = `${formatDollars(leftDollars ?? 0, { exact: true })} of ${formatDollars(limitDollars, { exact: true })} left`;
    } else {
      headline = `${formatDollars(lossSoFar, { exact: true })} of ${formatDollars(limitDollars, { exact: true })} allowed`;
    }
  } else if (limitDollars !== null) {
    headline =
      remainingMode === "left"
        ? `${formatDollars(limitDollars, { exact: true })} of ${formatDollars(limitDollars, { exact: true })} left`
        : `$0 of ${formatDollars(limitDollars, { exact: true })} allowed`;
  }

  return (
    <Card data-testid={`gauge-${id}`}>
      <Stack gap="xs">
        <Group justify="space-between" wrap="nowrap">
          <Text size="sm" c="dimmed" fw={500}>
            {title}
          </Text>
          {help && <HelpTip text={help} />}
        </Group>
        <Text size="xl" fw={700} className="tabular-nums">
          {headline}
        </Text>
        <Progress
          value={usedPct}
          color={color}
          size="md"
          radius="xl"
          role="meter"
          aria-label={title}
          aria-valuemin={0}
          aria-valuemax={100}
          aria-valuenow={Math.round(usedPct)}
        />
      </Stack>
    </Card>
  );
}

function activitySentence(job: Job): string {
  const name = JOB_PLAIN_NAME[job.kind];
  if (job.kind === "data_fetch" && job.result?.kind === "data_fetch") {
    const r = job.result;
    return `Downloaded ${pairLabel(r.symbol)} (${r.fetched.length} days)${r.failed.length === 0 ? " ✓" : `, ${r.failed.length} failed`}`;
  }
  if (job.kind === "backtest" && job.result?.kind === "backtest") {
    const first = job.result.runs[0];
    if (first) {
      const m = first.metrics;
      const outcome = m.net_pnl >= 0 ? `made ${formatDollars(m.net_pnl, { exact: true })}` : `lost ${formatDollars(Math.abs(m.net_pnl), { exact: true })}`;
      return `Test of ${strategyMeta(first.strategy).title} finished: ${outcome}`;
    }
  }
  if (job.kind === "replay" && job.result?.kind === "replay") {
    const r = job.result;
    const pnl = Number(r.net_pnl);
    const outcome = pnl >= 0 ? `made ${formatDollars(pnl, { exact: true })}` : `lost ${formatDollars(Math.abs(pnl), { exact: true })}`;
    return `Practice run of ${strategyMeta(r.strategy).title} finished: ${outcome}`;
  }
  if (job.status === "running") return `${name} is running…`;
  if (job.status === "failed") return `${name} stopped with an error`;
  if (job.status === "done") return `${name} finished ✓`;
  return `${name} (${job.status})`;
}

function latestResultSummary(reports: ReportSummary[], runsCount: number): { value: string; caption: string } {
  const latest = reports[0];
  if (latest) {
    const pnl = latest.metrics.net_pnl;
    return {
      value: formatDollars(pnl, { signed: true, exact: true }),
      caption: `${strategyMeta(latest.strategy).title} · ${spanWords(latest.first_bar, latest.last_bar)}`,
    };
  }
  if (runsCount > 0) {
    return { value: `${runsCount} run${runsCount === 1 ? "" : "s"}`, caption: "Open Results to inspect" };
  }
  return { value: "None yet", caption: "Run your first strategy test" };
}

export function HomePage() {
  const navigate = useNavigate();
  const { runs, run, overview, riskSettings, deskStatus, deskStatusText } =
    useOutletContext<ShellContext>();
  const { balance: prefBalance } = usePreferences();

  const jobsApi = useApi(() => api.jobs(6), "home-jobs");
  const reportsApi = useApi(api.reports, "home-reports");
  const ctraderApi = useApi(api.ctraderAccount, "home-ctrader-account");
  const dataApi = useApi(() => api.dataStatus("EURUSD"), "home-data-eurusd");

  const jobs = jobsApi.state.status === "ready" ? jobsApi.state.data : [];
  const reports = reportsApi.state.status === "ready" ? reportsApi.state.data : [];
  const hasData =
    dataApi.state.status === "ready" && dataApi.state.data.timeframes.some((t) => t.bars > 0);
  const leverageSet =
    riskSettings?.valid === true &&
    !riskSettings.fields.some((f) => f.path === "leverage.max_leverage" && f.value === null);
  const hasTest = reports.length > 0;
  const hasReplay = runs.some((r) => r.kind === "replay");

  const checklist = [
    {
      done: leverageSet,
      label: "Set your dollar limits",
      to: "/risk",
      icon: IconWallet,
    },
    {
      done: hasData,
      label: "Download market data",
      to: "/data",
      icon: IconDatabase,
    },
    {
      done: hasTest,
      label: "Test a strategy on history",
      to: "/strategies",
      icon: IconSparkles,
    },
    {
      done: hasReplay,
      label: "Start a practice run",
      to: "/strategies",
      icon: IconPlayerPlay,
    },
  ];
  const setupDone = checklist.every((step) => step.done);

  const balanceNum =
    overview?.balance !== null && overview?.balance !== undefined ? Number(overview.balance) : prefBalance;
  const dayPnl =
    overview?.day.pnl !== null && overview?.day.pnl !== undefined ? Number(overview.day.pnl) : null;
  const dailyPct = riskSettings ? readNumericField(riskSettings.fields, "loss_limits.daily_pct") : null;
  const ddPct = riskSettings ? readNumericField(riskSettings.fields, "loss_limits.max_drawdown_pct") : null;
  const latest = latestResultSummary(reports, runs.length);

  const dotColor = deskStatus === "ready" ? "teal" : deskStatus === "attention" ? "yellow" : "red";

  const primaryAction = !hasData || !leverageSet
    ? { label: "Start setup wizard", to: "/get-started", icon: IconCompass }
    : !hasTest
      ? { label: "Test a strategy", to: "/strategies", icon: IconSparkles }
      : { label: "View latest results", to: run ? `/results?run=${encodeURIComponent(run)}` : "/results", icon: IconArrowRight };

  return (
    <Stack gap="lg">
      {/* Status banner */}
      <Card>
        <Group justify="space-between" align="center" wrap="wrap" gap="md">
          <Group gap="sm" wrap="nowrap">
            <ThemeIcon size={40} radius="xl" color={dotColor} variant="light">
              <IconShieldCheck size={22} />
            </ThemeIcon>
            <Stack gap={2}>
              <Title order={3}>
                {deskStatus === "ready" ? "All good" : deskStatus === "attention" ? "Needs attention" : "Stopped"}
              </Title>
              <Text size="sm" c="dimmed">
                {deskStatusText}
              </Text>
            </Stack>
          </Group>
          <Button
            size="md"
            leftSection={<primaryAction.icon size={18} />}
            onClick={() => {
              void navigate(primaryAction.to);
            }}
          >
            {primaryAction.label}
          </Button>
        </Group>
      </Card>

      {/* cTrader Demo Account */}
      <Card withBorder data-testid="ctrader-account-card">
        <Group justify="space-between" align="center" wrap="wrap" gap="md">
          <Group gap="sm" wrap="nowrap">
            <ThemeIcon
              size={38}
              radius="xl"
              color={
                ctraderApi.state.status === "ready" && ctraderApi.state.data.connected
                  ? ctraderApi.state.data.mode === "live"
                    ? "red"
                    : "indigo"
                  : "gray"
              }
              variant="light"
            >
              <IconWallet size={20} />
            </ThemeIcon>
            <Stack gap={2}>
              <Group gap="xs">
                <Text fw={600} size="sm">
                  cTrader account
                </Text>
                {ctraderApi.state.status === "ready" && ctraderApi.state.data.connected ? (
                  <Badge
                    size="xs"
                    color={ctraderApi.state.data.mode === "live" ? "red" : "indigo"}
                    variant="filled"
                  >
                    {ctraderApi.state.data.mode.toUpperCase()}
                  </Badge>
                ) : (
                  <Badge size="xs" color="gray" variant="light">
                    {ctraderApi.state.status === "loading" ? "Checking…" : "Offline"}
                  </Badge>
                )}
              </Group>
              {ctraderApi.state.status === "ready" && ctraderApi.state.data.connected ? (
                <Text size="xs" c="dimmed">
                  {ctraderApi.state.data.account_id} · Open positions:{" "}
                  {ctraderApi.state.data.open_positions}
                </Text>
              ) : (
                <Text size="xs" c="dimmed">
                  {ctraderApi.state.status === "ready"
                    ? (ctraderApi.state.data.error ?? "Not connected")
                    : ctraderApi.state.status === "error"
                      ? ctraderApi.state.message
                      : "Connecting to cTrader…"}
                </Text>
              )}
            </Stack>
          </Group>

          <Group gap="lg" wrap="wrap">
            {ctraderApi.state.status === "ready" && ctraderApi.state.data.connected && (
              <>
                <Stack gap={0} align="flex-end">
                  <Text size="xs" c="dimmed">
                    Balance
                  </Text>
                  <Text fw={700} size="md" className="tabular-nums">
                    {ctraderApi.state.data.balance} {ctraderApi.state.data.currency}
                  </Text>
                </Stack>
                <Stack gap={0} align="flex-end">
                  <Text size="xs" c="dimmed">
                    Equity
                  </Text>
                  <Text fw={700} size="md" className="tabular-nums">
                    {ctraderApi.state.data.equity} {ctraderApi.state.data.currency}
                  </Text>
                </Stack>
              </>
            )}
            <Button
              size="xs"
              variant="light"
              leftSection={<IconRefresh size={14} />}
              onClick={ctraderApi.reload}
            >
              Refresh
            </Button>
          </Group>
        </Group>
      </Card>

      {/* Four key cards */}
      <SimpleGrid cols={{ base: 1, sm: 2, lg: 4 }} spacing="md">
        <Card>
          <Stack gap="xs">
            <Text size="sm" c="dimmed" fw={500}>
              Balance &amp; today
            </Text>
            <Text size="xl" fw={700} className="tabular-nums" data-testid="balance">
              {formatDollars(balanceNum, { exact: balanceNum < 1000 })}
            </Text>
            <Text
              size="sm"
              fw={500}
              className={dayPnl !== null && dayPnl > 0 ? "gain" : dayPnl !== null && dayPnl < 0 ? "loss" : ""}
            >
              {dayPnl === null ? "No trades today" : `Today: ${formatDollars(dayPnl, { signed: true, exact: true })}`}
            </Text>
          </Stack>
        </Card>

        <GaugeCard
          id="day"
          title="Losses allowed today"
          gauge={overview?.day ?? null}
          fallbackLimitDollars={dailyPct !== null ? dollarsFromPct(balanceNum, dailyPct) : null}
          remainingMode="left"
        />

        <GaugeCard
          id="drawdown"
          title="Down from your best"
          help={GLOSSARY.drawdown}
          gauge={overview?.drawdown ?? null}
          fallbackLimitDollars={ddPct !== null ? dollarsFromPct(balanceNum, ddPct) : null}
          remainingMode="allowed"
        />

        <Card
          style={{ cursor: "pointer" }}
          onClick={() => {
            void navigate(run ? `/results?run=${encodeURIComponent(run)}` : "/results");
          }}
        >
          <Stack gap="xs">
            <Text size="sm" c="dimmed" fw={500}>
              Latest result
            </Text>
            <Text
              size="xl"
              fw={700}
              className={
                latest.value.startsWith("+") ? "gain tabular-nums" : latest.value.startsWith("−") ? "loss tabular-nums" : "tabular-nums"
              }
            >
              {latest.value}
            </Text>
            <Text size="sm" c="dimmed" truncate>
              {latest.caption}
            </Text>
          </Stack>
        </Card>
      </SimpleGrid>

      <SimpleGrid cols={{ base: 1, md: 2 }} spacing="md">
        {/* What to do next */}
        <Card>
          <Stack gap="sm">
            <Group justify="space-between">
              <Title order={4}>{setupDone ? "Quick actions" : "What to do next"}</Title>
              <Button
                variant="subtle"
                size="compact-sm"
                onClick={() => {
                  void navigate("/get-started");
                }}
              >
                Re-run setup wizard
              </Button>
            </Group>
            <Stack gap="xs">
              {checklist.map((item) => (
                <Group
                  key={item.label}
                  justify="space-between"
                  p="xs"
                  style={{
                    borderRadius: 8,
                    cursor: "pointer",
                    border: "1px solid var(--mantine-color-default-border)",
                  }}
                  onClick={() => {
                    void navigate(item.to);
                  }}
                >
                  <Group gap="sm">
                    <ThemeIcon
                      size={26}
                      radius="xl"
                      color={item.done ? "teal" : "gray"}
                      variant={item.done ? "filled" : "light"}
                    >
                      {item.done ? <IconCheck size={14} /> : <IconCircle size={14} />}
                    </ThemeIcon>
                    <Text size="sm" fw={item.done ? 400 : 600} td={item.done ? "line-through" : undefined} c={item.done ? "dimmed" : undefined}>
                      {item.label}
                    </Text>
                  </Group>
                  <IconArrowRight size={16} opacity={0.5} />
                </Group>
              ))}
            </Stack>
          </Stack>
        </Card>

        {/* Recent activity */}
        <Card>
          <Stack gap="sm">
            <Group justify="space-between">
              <Title order={4}>Recent activity</Title>
              <Button
                variant="subtle"
                size="compact-sm"
                onClick={() => {
                  void navigate("/results?tab=activity");
                }}
              >
                See all
              </Button>
            </Group>
            {jobs.length === 0 ? (
              <Text size="sm" c="dimmed">
                Nothing has run yet. Start by downloading price data or testing a starter strategy.
              </Text>
            ) : (
              <Stack gap="xs">
                {jobs.slice(0, 5).map((job, idx) => (
                  <Stack key={job.id} gap={4}>
                    {idx > 0 && <Divider />}
                    <Group justify="space-between" wrap="nowrap">
                      <Text size="sm">{activitySentence(job)}</Text>
                      <Badge size="xs" variant="light" color={job.status === "done" ? "teal" : job.status === "failed" ? "red" : "gray"}>
                        {shortDateTime(job.created_at).split(",")[0]}
                      </Badge>
                    </Group>
                  </Stack>
                ))}
              </Stack>
            )}
          </Stack>
        </Card>
      </SimpleGrid>
    </Stack>
  );
}
