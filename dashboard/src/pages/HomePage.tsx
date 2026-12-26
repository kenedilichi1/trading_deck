import {
  Badge,
  Button,
  Card,
  Divider,
  Group,
  SimpleGrid,
  Stack,
  Text,
  ThemeIcon,
  Title,
} from "@mantine/core";
import {
  IconAlertOctagon,
  IconAlertTriangle,
  IconArrowRight,
  IconCircleCheck,
  IconCompass,
  IconDatabase,
  IconPlayerPlay,
  IconSparkles,
  IconWallet,
} from "@tabler/icons-react";
import { useNavigate, useOutletContext } from "react-router-dom";
import { api } from "../api/client";
import type { ShellContext } from "../components/Shell";
import { Money, RelativeTime } from "../components/ui/Numbers";
import { Stat } from "../components/ui/Layout";
import { GLOSSARY, shortDateTime } from "../lib/plainEnglish";
import { runWords } from "../lib/mode";
import { usePreferences } from "../lib/preferences";
import { dollarsFromPct, readNumericField } from "../lib/riskMath";
import { useNow } from "../lib/useNow";
import { useApi } from "../lib/useApi";
import { activitySentence, latestResult } from "./home/activity";
import { Checklist } from "./home/Checklist";
import { GaugeCard } from "./home/GaugeCard";
import { CurrencyShocks, NextEvent, nextHighImpact } from "./home/MarketNow";
import { OpenPositions } from "./home/OpenPositions";

const STATUS_LOOK = {
  ready: { color: "teal", Icon: IconCircleCheck, title: "All good" },
  attention: {
    color: "yellow",
    Icon: IconAlertTriangle,
    title: "Needs attention",
  },
  stopped: { color: "red", Icon: IconAlertOctagon, title: "Stopped" },
} as const;

export function HomePage() {
  const navigate = useNavigate();
  const now = useNow(60_000);
  const {
    runs,
    run,
    overview,
    overviewUpdatedAt,
    riskSettings,
    deskStatus,
    deskStatusText,
    mode,
  } = useOutletContext<ShellContext>();
  const { balance: prefBalance } = usePreferences();

  const jobsApi = useApi(() => api.jobs(6), "home-jobs");
  const reportsApi = useApi(api.reports, "home-reports");
  const ctraderApi = useApi(api.ctraderAccount, "home-ctrader-account", 30_000);
  const dataApi = useApi(() => api.dataStatus("EURUSD"), "home-data-eurusd");
  const intelApi = useApi(
    () => api.intelligenceSummary("EURUSD"),
    "home-intel",
    120_000,
  );
  const calendarApi = useApi(
    () => api.intelligenceCalendar({ days_ahead: 7, days_back: 0 }),
    "home-calendar",
    300_000,
  );

  const jobs = jobsApi.state.status === "ready" ? jobsApi.state.data : [];
  const reports =
    reportsApi.state.status === "ready" ? reportsApi.state.data : [];
  const broker =
    ctraderApi.state.status === "ready" && ctraderApi.state.data.connected
      ? ctraderApi.state.data
      : null;
  const hasData =
    dataApi.state.status === "ready" &&
    dataApi.state.data.timeframes.some((t) => t.bars > 0);
  const leverageSet =
    riskSettings?.valid === true &&
    !riskSettings.fields.some(
      (f) => f.path === "leverage.max_leverage" && f.value === null,
    );
  const hasTest = reports.length > 0;
  const hasReplay = runs.some((r) => r.kind === "replay");

  const steps = [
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
      label: `Start a ${runWords(mode).lower}`,
      to: "/strategies",
      icon: IconPlayerPlay,
    },
  ];

  // The broker's balance wins; a practice run's balance is next; the planned one is the last resort.
  const brokerBalance = broker?.balance != null ? Number(broker.balance) : null;
  const balance =
    brokerBalance ??
    (overview?.balance != null ? Number(overview.balance) : prefBalance);
  const balanceHint =
    broker !== null
      ? `${broker.mode === "live" ? "Live" : "Demo"} account at your broker${broker.equity ? ` · equity $${Number(broker.equity).toFixed(2)}` : ""}`
      : overview?.balance != null
        ? "Balance of the run on screen"
        : ctraderApi.state.status === "loading"
          ? "Checking your broker…"
          : "Planned balance from your settings. Your broker is not connected.";
  const dayPnl = overview?.day.pnl != null ? Number(overview.day.pnl) : null;
  const dailyPct = riskSettings
    ? readNumericField(riskSettings.fields, "loss_limits.daily_pct")
    : null;
  const ddPct = riskSettings
    ? readNumericField(riskSettings.fields, "loss_limits.max_drawdown_pct")
    : null;
  const latest = latestResult(reports, runs.length);
  const look = STATUS_LOOK[deskStatus];
  const intel = intelApi.state.status === "ready" ? intelApi.state.data : null;
  const event =
    calendarApi.state.status === "ready"
      ? nextHighImpact(calendarApi.state.data.events, now)
      : null;

  const primaryAction =
    !hasData || !leverageSet
      ? { label: "Start setup wizard", to: "/get-started", icon: IconCompass }
      : !hasTest
        ? { label: "Test a strategy", to: "/strategies", icon: IconSparkles }
        : {
            label: "View latest results",
            to: run ? `/results?run=${encodeURIComponent(run)}` : "/results",
            icon: IconArrowRight,
          };

  return (
    <Stack gap="lg">
      <Card
        style={{ borderLeft: `4px solid var(--mantine-color-${look.color}-5)` }}
      >
        <Group justify="space-between" align="center" wrap="wrap" gap="md">
          <Group gap="sm" wrap="nowrap">
            <ThemeIcon size={40} radius="xl" color={look.color} variant="light">
              <look.Icon size={22} aria-hidden="true" />
            </ThemeIcon>
            <Stack gap={2}>
              <Title order={2}>{look.title}</Title>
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

      <SimpleGrid cols={{ base: 1, sm: 2, lg: 4 }} spacing="md">
        <div data-testid="balance-card">
          <Stat
            label="Account balance"
            value={
              <span data-testid="balance">
                <Money value={balance} tone="none" compact={balance >= 1000} />
              </span>
            }
            hint={balanceHint}
            loading={ctraderApi.state.status === "loading" && overview === null}
          />
        </div>
        <div data-testid="today-pnl">
          <Stat
            label="Today's result"
            value={
              dayPnl === null ? (
                "No trades today"
              ) : (
                <Money value={dayPnl} signed />
              )
            }
            hint={
              dayPnl === null
                ? "Nothing closed or open yet today."
                : "Closed and open trades since midnight UTC"
            }
          />
        </div>
        <GaugeCard
          id="day"
          title="Losses allowed today"
          gauge={overview?.day ?? null}
          fallbackLimitDollars={
            dailyPct !== null ? dollarsFromPct(balance, dailyPct) : null
          }
          remainingMode="left"
        />
        <GaugeCard
          id="drawdown"
          title="Down from your best"
          help={GLOSSARY.drawdown}
          gauge={overview?.drawdown ?? null}
          fallbackLimitDollars={
            ddPct !== null ? dollarsFromPct(balance, ddPct) : null
          }
          remainingMode="allowed"
        />
      </SimpleGrid>

      <SimpleGrid cols={{ base: 1, md: 3 }} spacing="md">
        <div style={{ gridColumn: "span 2" }}>
          <OpenPositions
            positions={overview?.open_positions ?? null}
            updatedAt={overviewUpdatedAt}
          />
        </div>
        <Stack gap="md">
          <NextEvent event={event} />
          {intel && (
            <CurrencyShocks
              base={intel.snapshot.base_shock}
              quote={intel.snapshot.quote_shock}
              pair="EUR/USD"
            />
          )}
        </Stack>
      </SimpleGrid>

      <SimpleGrid cols={{ base: 1, md: 2 }} spacing="md">
        <Stack gap="md">
          <Checklist
            steps={steps}
            shortcuts={[
              { label: "Test a strategy", to: "/strategies" },
              { label: "Open charts", to: "/charts" },
              { label: "Read the news", to: "/news" },
            ]}
          />
          <Card
            component="button"
            type="button"
            ta="left"
            style={{ cursor: "pointer", color: "inherit" }}
            onClick={() => {
              void navigate(
                run ? `/results?run=${encodeURIComponent(run)}` : "/results",
              );
            }}
            aria-label="Latest result. Open Results."
          >
            <Stack gap={6}>
              <Text size="sm" c="dimmed" fw={500}>
                Latest result
              </Text>
              <Text size="xl" fw={700} className="num">
                {latest.pnl !== null ? (
                  <Money value={latest.pnl} signed />
                ) : (
                  latest.text
                )}
              </Text>
              <Text size="sm" c="dimmed" truncate>
                {latest.caption}
              </Text>
            </Stack>
          </Card>
        </Stack>

        <Card>
          <Stack gap="sm">
            <Group justify="space-between">
              <Title order={4}>Recent activity</Title>
              <Button
                variant="subtle"
                size="compact-sm"
                onClick={() => void navigate("/results?tab=activity")}
              >
                See all
              </Button>
            </Group>
            {jobs.length === 0 ? (
              <Text size="sm" c="dimmed">
                Nothing has run yet. Start by downloading price data or testing
                a starter strategy.
              </Text>
            ) : (
              <Stack gap="xs">
                {jobs.slice(0, 6).map((job, idx) => (
                  <Stack key={job.id} gap={4}>
                    {idx > 0 && <Divider />}
                    <Group justify="space-between" wrap="nowrap">
                      <Text size="sm">{activitySentence(job, mode)}</Text>
                      <Badge
                        size="xs"
                        variant="light"
                        color={
                          job.status === "done"
                            ? "teal"
                            : job.status === "failed"
                              ? "red"
                              : "gray"
                        }
                        title={shortDateTime(job.created_at)}
                      >
                        <RelativeTime past iso={job.created_at} />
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
