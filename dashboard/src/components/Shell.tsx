import {
  ActionIcon,
  Alert,
  AppShell,
  Badge,
  Box,
  Burger,
  Group,
  NavLink,
  Stack,
  Text,
  Tooltip,
  useComputedColorScheme,
  useMantineColorScheme,
} from "@mantine/core";
import { useDisclosure } from "@mantine/hooks";
import {
  IconAlertOctagon,
  IconCalendarEvent,
  IconChartBar,
  IconChartCandle,
  IconCompass,
  IconDatabase,
  IconFlask,
  IconHome,
  IconMoon,
  IconNews,
  IconShieldCheck,
  IconSparkles,
  IconSun,
  IconWallet,
} from "@tabler/icons-react";
import { useEffect, useRef } from "react";
import { Outlet, useLocation, useNavigate, useSearchParams } from "react-router-dom";
import { api } from "../api/client";
import type { AccountMode, Overview, RiskSettingsView, RunInfo } from "../api/types";
import { usePreferences } from "../lib/preferences";
import { formatDollars, readNumericField } from "../lib/riskMath";
import { useSession } from "../lib/session";
import { useApi } from "../lib/useApi";
import { ActivityBadge } from "./ActivityMonitor";

export type DeskStatus = "ready" | "attention" | "stopped";

export interface ShellContext {
  runs: RunInfo[];
  run: string | null;
  overview: Overview | null;
  riskSettings: RiskSettingsView | null;
  deskStatus: DeskStatus;
  deskStatusText: string;
  reloadOverview: () => void;
  reloadRuns: () => void;
  reloadRisk: () => void;
}

const NAV_ITEMS = [
  { to: "/", label: "Home", icon: IconHome, end: true },
  { to: "/get-started", label: "Get started", icon: IconCompass, end: false },
  { to: "/risk", label: "My money & risk", icon: IconWallet, end: false },
  { to: "/strategies", label: "Strategies", icon: IconSparkles, end: false },
  { to: "/charts", label: "Charts", icon: IconChartCandle, end: false },
  { to: "/day-review", label: "Day review", icon: IconCalendarEvent, end: false },
  { to: "/research", label: "Research lab", icon: IconFlask, end: false },
  { to: "/results", label: "Results", icon: IconChartBar, end: false },
  { to: "/news", label: "News", icon: IconNews, end: false },
  { to: "/data", label: "Market data", icon: IconDatabase, end: false },
  { to: "/safety", label: "Safety", icon: IconShieldCheck, end: false },
] as const;

const REFRESH_MS = 5000;

export function ModeBadge({ mode }: { mode: AccountMode | null }) {
  if (mode === "live") {
    return (
      <Badge color="red" variant="filled" size="sm" data-testid="mode-badge" data-mode="live">
        LIVE · Real money
      </Badge>
    );
  }
  return (
    <Badge
      color={mode === "unknown" ? "gray" : "indigo"}
      variant="light"
      size="sm"
      data-testid="mode-badge"
      data-mode={mode ?? "demo"}
    >
      {mode === "unknown" ? "Mode unknown" : "Demo"}
    </Badge>
  );
}

function StatusLight({ status }: { status: DeskStatus }) {
  const color = status === "ready" ? "teal" : status === "attention" ? "yellow" : "red";
  const label = status === "ready" ? "Ready" : status === "attention" ? "Needs attention" : "Stopped";
  const dot = status === "ready" ? "#12b886" : status === "attention" ? "#fab005" : "#fa5252";
  return (
    <Badge
      variant="light"
      color={color}
      size="sm"
      data-testid="status-light"
      data-status={status}
      leftSection={
        <Box
          component="span"
          aria-hidden="true"
          style={{
            display: "inline-block",
            width: 8,
            height: 8,
            borderRadius: "50%",
            backgroundColor: dot,
          }}
        />
      }
    >
      {label}
    </Badge>
  );
}

function SignInBanner() {
  const session = useSession();
  if (!session.loaded || session.active || !session.required) return null;
  return (
    <Alert color="yellow" variant="light" mb="md" role="status" aria-label="Not signed in">
      <strong>View-only mode.</strong> To change settings or start runs, open the dashboard using
      your sign-in link.
    </Alert>
  );
}

function deriveStatus(
  overview: Overview | null,
  risk: RiskSettingsView | null,
): { status: DeskStatus; text: string; mode: AccountMode } {
  const modeField = risk?.fields.find((f) => f.path === "account_mode")?.value;
  const mode: AccountMode =
    overview?.account_mode ?? (modeField === "live" ? "live" : modeField === "demo" ? "demo" : "demo");
  const modeText = mode === "live" ? "real money" : "demo";

  if (overview?.kill_switch.engaged) {
    const why = overview.kill_switch.reason ? ` (${overview.kill_switch.reason})` : "";
    return {
      status: "stopped",
      text: `Stopped: trading is paused${why}. Open trades keep their stop-loss.`,
      mode,
    };
  }
  if (risk && !risk.valid) {
    return {
      status: "attention",
      text: "Needs attention: your safety settings file could not be read. Open My money & risk to check it.",
      mode,
    };
  }
  if (risk && risk.fields.some((f) => f.path === "leverage.max_leverage" && f.value === null)) {
    return {
      status: "attention",
      text: "Needs attention: trading is currently turned off. Finish Get started or open My money & risk → Advanced.",
      mode,
    };
  }
  const riskPct = risk ? readNumericField(risk.fields, "per_trade.risk_pct") : null;
  const presetLabel =
    riskPct === 1 ? "very careful" : riskPct === 2 ? "careful" : riskPct === 3 ? "standard" : "custom";
  return {
    status: "ready",
    text: `Ready: practising on ${modeText} with ${presetLabel} limits.`,
    mode,
  };
}

function ColorSchemeButton() {
  const { setColorScheme } = useMantineColorScheme();
  const computed = useComputedColorScheme("light", { getInitialValueInEffect: true });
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
  const location = useLocation();
  const navigate = useNavigate();
  const { balance: prefBalance } = usePreferences();

  const runsApi = useApi(api.runs, "runs");
  const riskApi = useApi(api.riskSettings, "shell-risk");
  const runs = runsApi.state.status === "ready" ? runsApi.state.data : [];

  const paramRun = params.get("run");
  const selectedRun =
    paramRun !== null && runs.some((r) => r.id === paramRun)
      ? paramRun
      : paramRun !== null
        ? paramRun
        : (runs[0]?.id ?? null);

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

  const overview = overviewApi.state.status === "ready" ? overviewApi.state.data : null;
  const riskSettings = riskApi.state.status === "ready" ? riskApi.state.data : null;
  const { status, text, mode } = deriveStatus(overview, riskSettings);

  const displayBalance =
    overview?.balance !== null && overview?.balance !== undefined
      ? formatDollars(Number(overview.balance), { exact: Number(overview.balance) < 1000 })
      : formatDollars(prefBalance);

  const search = selectedRun ? `?run=${encodeURIComponent(selectedRun)}` : "";

  const isActiveNav = (to: string, end: boolean) => {
    if (end) return location.pathname === "/";
    if (to === "/risk" && location.pathname.startsWith("/settings")) return true;
    if (
      to === "/results" &&
      (location.pathname.startsWith("/decisions") ||
        location.pathname.startsWith("/journal") ||
        location.pathname.startsWith("/jobs"))
    ) {
      return true;
    }
    if (to === "/safety" && location.pathname.startsWith("/system")) return true;
    return location.pathname.startsWith(to);
  };

  return (
    <AppShell
      header={{ height: 60 }}
      navbar={{ width: 240, breakpoint: "sm", collapsed: { mobile: !opened } }}
      padding="lg"
    >
      <AppShell.Header>
        <Group h="100%" px="md" justify="space-between" wrap="nowrap">
          <Group gap="sm" wrap="nowrap">
            <Burger opened={opened} onClick={toggle} hiddenFrom="sm" size="sm" aria-label="Toggle navigation" />
            <Text
              fw={700}
              size="md"
              style={{ cursor: "pointer", letterSpacing: "-0.01em" }}
              onClick={() => {
                void navigate("/");
              }}
            >
              Trading Desk
            </Text>
            <ModeBadge mode={mode} />
          </Group>

          <Group gap="sm" wrap="nowrap">
            <Box visibleFrom="xs">
              <Text size="sm" fw={600} data-testid="header-balance" aria-label="Account balance">
                {displayBalance}
              </Text>
            </Box>
            <StatusLight status={status} />
            <ActivityBadge />
            <ColorSchemeButton />
          </Group>
        </Group>
      </AppShell.Header>

      <AppShell.Navbar p="sm">
        <Stack gap={4} component="nav" aria-label="Pages">
          {NAV_ITEMS.map((item) => {
            const Icon = item.icon;
            const active = isActiveNav(item.to, item.end);
            return (
              <NavLink
                key={item.to}
                label={item.label}
                leftSection={<Icon size={18} stroke={1.7} />}
                active={active}
                variant="light"
                onClick={() => {
                  close();
                  void navigate({ pathname: item.to, search: item.to === "/" || item.to === "/results" || item.to === "/safety" ? search : "" });
                }}
              />
            );
          })}
        </Stack>
        <Box mt="auto" pt="md" px="xs">
          <Text size="xs" c="dimmed" hiddenFrom="xs">
            Balance: {displayBalance}
          </Text>
          <Text size="xs" c="dimmed">
            {mode === "live" ? "Live trading account" : "Demo mode — no real money at risk"}
          </Text>
        </Box>
      </AppShell.Navbar>

      <AppShell.Main>
        <Box maw={1160} mx="auto">
          <SignInBanner />
          {overview?.kill_switch.engaged && (
            <Alert
              color="red"
              variant="filled"
              icon={<IconAlertOctagon size={18} />}
              title="Trading is stopped"
              mb="md"
              role="alert"
            >
              No new trades are being placed. Open trades keep their stop-loss.
              {overview.kill_switch.reason ? ` Reason: ${overview.kill_switch.reason}` : ""}
            </Alert>
          )}
          <Outlet
            context={
              {
                runs,
                run: selectedRun,
                overview,
                riskSettings,
                deskStatus: status,
                deskStatusText: text,
                reloadOverview: overviewApi.reload,
                reloadRuns: runsApi.reload,
                reloadRisk: riskApi.reload,
              } satisfies ShellContext
            }
          />
        </Box>
      </AppShell.Main>
    </AppShell>
  );
}
