import {
  ActionIcon,
  Alert,
  AppShell,
  Badge,
  Box,
  Burger,
  Button,
  Group,
  Text,
  Tooltip,
  useComputedColorScheme,
  useMantineColorScheme,
} from "@mantine/core";
import { useDisclosure, useLocalStorage, useMediaQuery } from "@mantine/hooks";
import {
  IconAlertOctagon,
  IconBroadcast,
  IconMoon,
  IconSearch,
  IconSun,
} from "@tabler/icons-react";
import { Suspense, useEffect, useRef } from "react";
import { Link, Outlet, useSearchParams } from "react-router-dom";
import { api, type CTraderAccountView } from "../api/client";
import type {
  AccountMode,
  Overview,
  RiskSettingsView,
  RunInfo,
} from "../api/types";
import { usePreferences } from "../lib/preferences";
import { formatDollars, readNumericField } from "../lib/riskMath";
import { useSession } from "../lib/session";
import { useApi } from "../lib/useApi";
import { ActivityBadge } from "./ActivityMonitor";
import { ErrorBoundary } from "./ErrorBoundary";
import { CommandPalette, openCommandPalette } from "./shell/CommandPalette";
import { KillSwitchControl } from "./shell/KillSwitchControl";
import { Sidebar } from "./shell/Sidebar";
import { Loading } from "./States";
import { FreshnessChip, StatusChip, type DeskStatusKind } from "./ui/Chips";
import { describeBalance } from "../lib/balance";
import { describeFetchAge } from "../lib/freshness";
import { useNow } from "../lib/useNow";

export type DeskStatus = DeskStatusKind;

export interface ShellContext {
  runs: RunInfo[];
  run: string | null;
  overview: Overview | null;
  /** When the overview last arrived (ISO), for "updated 5 s ago" labels. */
  overviewUpdatedAt: string | null;
  riskSettings: RiskSettingsView | null;
  deskStatus: DeskStatus;
  deskStatusText: string;
  /** The account mode every piece of mode-dependent wording keys off. */
  mode: AccountMode;
  /** The broker account when connected (one shared fetch), and whether it is still loading. */
  broker: CTraderAccountView | null;
  brokerLoading: boolean;
  reloadOverview: () => void;
  reloadRuns: () => void;
  reloadRisk: () => void;
}

const REFRESH_MS = 5000;

export function ModeBadge({ mode }: { mode: AccountMode | null }) {
  if (mode === "live") {
    return (
      <Badge
        color="red"
        variant="filled"
        size="lg"
        leftSection={<IconBroadcast size={14} aria-hidden="true" />}
        data-testid="mode-badge"
        data-mode="live"
        style={{ letterSpacing: "0.04em", flexShrink: 0 }}
      >
        LIVE · Real money
      </Badge>
    );
  }
  return (
    <Badge
      color={mode === "unknown" ? "gray" : "indigo"}
      variant="light"
      size="md"
      data-testid="mode-badge"
      data-mode={mode ?? "demo"}
      style={{ flexShrink: 0 }}
    >
      {mode === "unknown" ? "Mode unknown" : "Demo · Practice money"}
    </Badge>
  );
}

function SignInBanner() {
  const session = useSession();
  if (!session.loaded || session.active || !session.required) return null;
  return (
    <Alert
      color="yellow"
      variant="light"
      mb="md"
      role="status"
      aria-label="Not signed in"
    >
      <strong>View-only mode.</strong> To change settings or start runs, open
      the dashboard using your sign-in link.
    </Alert>
  );
}

/** Live if ANY source says live: a practice run on screen must never hide a live account. */
export function deriveMode(
  overview: Overview | null,
  risk: RiskSettingsView | null,
  brokerMode: string | null,
): AccountMode {
  const modeField = risk?.fields.find((f) => f.path === "account_mode")?.value;
  if (
    overview?.account_mode === "live" ||
    modeField === "live" ||
    brokerMode === "live"
  )
    return "live";
  return overview?.account_mode ?? "demo";
}

function deriveStatus(
  overview: Overview | null,
  risk: RiskSettingsView | null,
  mode: AccountMode,
): { status: DeskStatus; text: string } {
  if (overview?.kill_switch.engaged) {
    const why = overview.kill_switch.reason
      ? ` (${overview.kill_switch.reason})`
      : "";
    return {
      status: "stopped",
      text: `Stopped: trading is paused${why}. Open trades keep their stop-loss.`,
    };
  }
  if (risk && !risk.valid) {
    return {
      status: "attention",
      text: "Needs attention: your safety settings file could not be read. Open My money & risk to check it.",
    };
  }
  if (
    risk &&
    risk.fields.some(
      (f) => f.path === "leverage.max_leverage" && f.value === null,
    )
  ) {
    return {
      status: "attention",
      text: "Needs attention: trading is currently turned off. Finish Get started or open My money & risk → Advanced.",
    };
  }
  const riskPct = risk
    ? readNumericField(risk.fields, "per_trade.risk_pct")
    : null;
  const presetLabel =
    riskPct === 1
      ? "very careful"
      : riskPct === 2
        ? "careful"
        : riskPct === 3
          ? "standard"
          : "custom";
  return {
    status: "ready",
    text:
      mode === "live"
        ? `Ready: live on real money with ${presetLabel} limits.`
        : `Ready: practising on demo with ${presetLabel} limits.`,
  };
}

function ColorSchemeButton() {
  const { setColorScheme } = useMantineColorScheme();
  const computed = useComputedColorScheme("light", {
    getInitialValueInEffect: true,
  });
  const isDark = computed === "dark";
  return (
    <Tooltip label={isDark ? "Switch to light mode" : "Switch to dark mode"}>
      <ActionIcon
        variant="subtle"
        color="gray"
        size="md"
        aria-label={isDark ? "Switch to light mode" : "Switch to dark mode"}
        onClick={() => {
          setColorScheme(isDark ? "light" : "dark");
        }}
      >
        {isDark ? <IconSun size={18} /> : <IconMoon size={18} />}
      </ActionIcon>
    </Tooltip>
  );
}

export function Shell() {
  const [opened, { toggle, close }] = useDisclosure();
  const [params] = useSearchParams();
  const isMobile = useMediaQuery("(max-width: 48em)");
  const [navCollapsed, setNavCollapsed] = useLocalStorage<boolean>({
    key: "desk-nav-collapsed",
    defaultValue: false,
  });
  const collapsed = navCollapsed && !isMobile;
  const { balance: prefBalance } = usePreferences();

  const runsApi = useApi(api.runs, "runs");
  const riskApi = useApi(api.riskSettings, "shell-risk");
  const brokerApi = useApi(api.ctraderAccount, "shell-ctrader", 30_000);
  const runs = runsApi.state.status === "ready" ? runsApi.state.data : [];

  const paramRun = params.get("run");
  const selectedRun = paramRun !== null ? paramRun : (runs[0]?.id ?? null);

  // Re-fetch runs if a URL references a brand-new replay run not yet listed.
  const reloadedFor = useRef<string | null>(null);
  useEffect(() => {
    if (
      runsApi.state.status === "ready" &&
      paramRun !== null &&
      !runsApi.state.data.some((r) => r.id === paramRun) &&
      reloadedFor.current !== paramRun
    ) {
      reloadedFor.current = paramRun;
      runsApi.reload();
    }
  }, [runsApi, paramRun]);

  const overviewApi = useApi(
    () => (selectedRun ? api.overview(selectedRun) : Promise.resolve(null)),
    selectedRun ?? "no-run",
    selectedRun ? REFRESH_MS : undefined,
  );

  const overview =
    overviewApi.state.status === "ready" ? overviewApi.state.data : null;
  const riskSettings =
    riskApi.state.status === "ready" ? riskApi.state.data : null;
  const broker =
    brokerApi.state.status === "ready" && brokerApi.state.data.connected
      ? brokerApi.state.data
      : null;
  const mode = deriveMode(overview, riskSettings, broker?.mode ?? null);
  const { status, text } = deriveStatus(overview, riskSettings, mode);
  const live = mode === "live";
  const engaged = overview?.kill_switch.engaged === true;

  useEffect(() => {
    document.title = live ? "LIVE · Trading Desk" : "Trading Desk";
  }, [live]);

  // Where the balance comes from matters: the broker's figure, a practice run's, or the owner's plan.
  const balanceInfo = describeBalance({
    broker,
    runBalance: overview?.balance != null ? Number(overview.balance) : null,
    planned: prefBalance,
    brokerLoading: brokerApi.state.status === "loading",
  });
  const balanceSource = balanceInfo.source;
  const displayBalance = formatDollars(balanceInfo.amount, {
    exact: balanceInfo.amount < 1000,
  });
  const balanceLabel = [balanceInfo.hint, balanceInfo.note]
    .filter(Boolean)
    .join(". ");

  const clock = useNow(15_000);
  const balanceFreshness =
    balanceSource === "broker"
      ? describeFetchAge(brokerApi.updatedAt, clock, 90_000, "Balance")
      : balanceSource === "run"
        ? describeFetchAge(overviewApi.updatedAt, clock, 20_000, "Balance")
        : null;

  const search = selectedRun ? `?run=${encodeURIComponent(selectedRun)}` : "";

  return (
    <AppShell
      header={{ height: 64 }}
      navbar={{
        width: collapsed ? 68 : 232,
        breakpoint: "sm",
        collapsed: { mobile: !opened },
      }}
      padding="lg"
    >
      <a href="#main" className="skip-link">
        Skip to content
      </a>
      {live && (
        <div
          className="live-frame"
          data-testid="live-frame"
          aria-hidden="true"
        />
      )}
      <AppShell.Header
        style={
          live
            ? {
                borderBottom: "3px solid var(--desk-live)",
                background: "var(--desk-live-soft)",
              }
            : undefined
        }
      >
        <Group h="100%" px="md" justify="space-between" wrap="nowrap">
          <Group gap="sm" wrap="nowrap">
            <Burger
              opened={opened}
              onClick={toggle}
              hiddenFrom="sm"
              size="sm"
              aria-label="Toggle navigation"
            />
            <Text
              visibleFrom="sm"
              component={Link}
              to={{ pathname: "/", search }}
              fw={700}
              size="md"
              style={{
                letterSpacing: "-0.01em",
                color: "inherit",
                textDecoration: "none",
                whiteSpace: "nowrap",
              }}
            >
              Trading Desk
            </Text>
            <ModeBadge mode={mode} />
          </Group>

          <Group gap="sm" wrap="nowrap">
            <Tooltip label={balanceLabel}>
              <Box
                visibleFrom="xs"
                data-testid="header-balance"
                data-source={balanceSource}
                aria-label={`Account balance. ${balanceLabel}`}
              >
                <Text size="sm" fw={700} className="num" component="span">
                  {displayBalance}
                </Text>
                {balanceSource === "planned" && (
                  <Text size="xs" c="dimmed" component="span" ml={4}>
                    planned
                  </Text>
                )}
                {balanceFreshness && (
                  <Box
                    component="span"
                    ml={6}
                    style={{ display: "inline-block" }}
                  >
                    <FreshnessChip compact freshness={balanceFreshness} />
                  </Box>
                )}
              </Box>
            </Tooltip>
            <StatusChip status={status} />
            <Box visibleFrom="md">
              <ActivityBadge mode={mode} />
            </Box>
            <Button
              variant="default"
              size="compact-md"
              leftSection={<IconSearch size={14} />}
              rightSection={
                <Text size="xs" c="dimmed" visibleFrom="md">
                  Ctrl K
                </Text>
              }
              visibleFrom="sm"
              onClick={openCommandPalette}
              aria-label="Search pages"
            >
              Search
            </Button>
            <ColorSchemeButton />
            <KillSwitchControl
              run={selectedRun}
              engaged={engaged}
              reason={overview?.kill_switch.reason ?? null}
              search={search}
              onChanged={overviewApi.reload}
            />
          </Group>
        </Group>
      </AppShell.Header>

      <AppShell.Navbar style={{ display: "flex", flexDirection: "column" }}>
        <Sidebar
          collapsed={collapsed}
          onToggleCollapsed={() => {
            setNavCollapsed((c) => !c);
          }}
          onNavigate={close}
          search={search}
          footer={
            live
              ? "Live trading account. Real money."
              : "Demo mode: no real money at risk"
          }
        />
      </AppShell.Navbar>
      <CommandPalette search={search} />

      <AppShell.Main id="main">
        <Box maw={1240} mx="auto">
          <SignInBanner />
          {engaged && (
            <Alert
              color="red"
              variant="filled"
              icon={<IconAlertOctagon size={18} />}
              title="Trading is stopped"
              mb="md"
              role="alert"
            >
              No new trades are being placed. Open trades keep their stop-loss.
              {overview.kill_switch.reason
                ? ` Reason: ${overview.kill_switch.reason}`
                : ""}
            </Alert>
          )}
          <ErrorBoundary>
            <Suspense fallback={<Loading />}>
              <Outlet
                context={
                  {
                    runs,
                    run: selectedRun,
                    overview,
                    overviewUpdatedAt: overviewApi.updatedAt,
                    riskSettings,
                    deskStatus: status,
                    deskStatusText: text,
                    mode,
                    broker,
                    brokerLoading: brokerApi.state.status === "loading",
                    reloadOverview: overviewApi.reload,
                    reloadRuns: runsApi.reload,
                    reloadRisk: riskApi.reload,
                  } satisfies ShellContext
                }
              />
            </Suspense>
          </ErrorBoundary>
        </Box>
      </AppShell.Main>
    </AppShell>
  );
}
