import { ActionIcon, Alert, AppShell, Badge, Box, Burger, Button, Group, SegmentedControl, Text, Tooltip, useComputedColorScheme, useMantineColorScheme } from "@mantine/core";
import { useDisclosure, useLocalStorage, useMediaQuery } from "@mantine/hooks";
import { IconAlertOctagon, IconBroadcast, IconMoon, IconSearch, IconSun } from "@tabler/icons-react";
import { Suspense, useEffect, useRef } from "react";
import { Link, Outlet, useSearchParams } from "react-router-dom";
import { api } from "@/api/client";
import type { AccountMode } from "@/types/api";
import type { CryptoMode, MarketScope } from "@/types/crypto";
import { usePreferences } from "@/providers/preferences";
import { formatDollars } from "@/utils/riskMath";
import { useSession } from "@/providers/session";
import { useApi } from "@/hooks/useApi";
import { ActivityBadge } from "@/components/ActivityMonitor";
import { ErrorBoundary } from "@/components/ErrorBoundary";
import { CommandPalette, openCommandPalette } from "@/components/shell/CommandPalette";
import { AutopilotPill } from "@/components/shell/AutopilotPill";
import { KillSwitchControl } from "@/components/shell/KillSwitchControl";
import { Sidebar } from "@/components/shell/Sidebar";
import { Loading } from "@/components/States";
import { FreshnessChip, StatusChip } from "@/components/ui/Chips";
import { describeBalance } from "@/utils/balance";
import { describeFetchAge } from "@/utils/freshness";
import { useNow } from "@/hooks/useNow";
import type { ShellContext } from "@/types/shell";
import { deriveMode, deriveStatus } from "@/utils/deskStatus";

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

export function CryptoModeBadge({ mode }: { mode: CryptoMode | null }) {
  const resolved = mode ?? "paper";
  if (resolved === "live") {
    return (
      <Badge
        color="red"
        variant="filled"
        size="md"
        leftSection={<IconBroadcast size={14} aria-hidden="true" />}
        data-testid="crypto-mode-badge"
        data-mode="live"
        style={{ letterSpacing: "0.04em", flexShrink: 0 }}
      >
        Crypto · LIVE
      </Badge>
    );
  }
  if (resolved === "testnet") {
    return (
      <Badge
        color="orange"
        variant="light"
        size="md"
        data-testid="crypto-mode-badge"
        data-mode="testnet"
        style={{ flexShrink: 0 }}
      >
        Crypto · Testnet
      </Badge>
    );
  }
  return (
    <Badge
      color="teal"
      variant="light"
      size="md"
      data-testid="crypto-mode-badge"
      data-mode="paper"
      style={{ flexShrink: 0 }}
    >
      Crypto · Paper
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
  const [marketScope, setMarketScope] = useLocalStorage<MarketScope>({
    key: "desk-market-scope",
    defaultValue: "all",
  });
  const collapsed = navCollapsed && !isMobile;
  const { balance: prefBalance } = usePreferences();

  const runsApi = useApi(api.runs, "runs");
  const riskApi = useApi(api.riskSettings, "shell-risk");
  const brokerApi = useApi(api.ctraderAccount, "shell-ctrader", 30_000);
  const cryptoApi = useApi(
    () =>
      typeof api.cryptoStatus === "function"
        ? api.cryptoStatus().catch(() => null)
        : Promise.resolve(null),
    "shell-crypto",
    REFRESH_MS,
  );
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
  const cryptoStatus =
    cryptoApi.state.status === "ready" ? cryptoApi.state.data : null;
  const mode = deriveMode(overview, riskSettings, broker?.mode ?? null);
  const { status, text } = deriveStatus(overview, riskSettings, mode);
  const live = mode === "live";
  const engaged = overview?.kill_switch.engaged === true;
  const globalKilled = cryptoStatus?.global_kill_switch.engaged === true;
  const cryptoKilled = cryptoStatus?.kill_switch.engaged === true;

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
            <SegmentedControl
              size="xs"
              data-testid="market-switcher"
              aria-label="Market view"
              value={marketScope}
              onChange={(value) => {
                setMarketScope(value);
              }}
              data={[
                { label: "All", value: "all" },
                { label: "Forex", value: "forex" },
                { label: "Crypto", value: "crypto" },
              ]}
            />
            {marketScope !== "crypto" && <ModeBadge mode={mode} />}
            {marketScope !== "forex" && (
              <CryptoModeBadge mode={cryptoStatus?.mode ?? null} />
            )}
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
            {marketScope === "crypto" && <AutopilotPill />}
            <KillSwitchControl
              run={selectedRun}
              engaged={engaged}
              reason={overview?.kill_switch.reason ?? null}
              search={search}
              onChanged={() => {
                overviewApi.reload();
                cryptoApi.reload();
              }}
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
          {globalKilled && (
            <Alert
              color="red"
              variant="filled"
              icon={<IconAlertOctagon size={18} />}
              title="All trading is stopped (Forex & Crypto)"
              mb="md"
              role="alert"
              data-testid="global-kill-banner"
            >
              No new Forex or Crypto trades are being placed. Open trades keep
              their stop-loss.
              {cryptoStatus.global_kill_switch.reason
                ? ` Reason: ${cryptoStatus.global_kill_switch.reason}`
                : ""}
            </Alert>
          )}
          {cryptoKilled && !globalKilled && (
            <Alert
              color="orange"
              variant="filled"
              icon={<IconAlertOctagon size={18} />}
              title="Crypto trading is stopped — Forex unaffected"
              mb="md"
              role="alert"
              data-testid="crypto-kill-banner"
            >
              No new crypto trades are being placed. Forex trading continues
              normally.
              {cryptoStatus.kill_switch.reason
                ? ` Reason: ${cryptoStatus.kill_switch.reason}`
                : ""}
            </Alert>
          )}
          {engaged && !globalKilled && (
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
                    marketScope,
                    setMarketScope,
                    cryptoStatus,
                    reloadCryptoStatus: cryptoApi.reload,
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

