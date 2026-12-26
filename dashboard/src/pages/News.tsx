import {
  Alert,
  Badge,
  Button,
  Card,
  Divider,
  Group,
  NativeSelect,
  SimpleGrid,
  Stack,
  Table,
  Text,
  Title,
} from "@mantine/core";
import { notifications } from "@mantine/notifications";
import {
  IconCalendarEvent,
  IconCheck,
  IconNews,
  IconRefresh,
  IconShieldCheck,
  IconUpload,
} from "@tabler/icons-react";
import { useState } from "react";
import { useNavigate, useOutletContext } from "react-router-dom";
import { api } from "@/api/client";
import type { ShellContext } from "@/components/Shell";
import { Empty, ErrorNote, Loaded } from "@/components/States";
import { ImportCalendarModal } from "./news/ImportCalendarModal";
import { PageHeader } from "@/components/ui/Layout";
import {
  type BlackoutRule,
  blackoutWindows,
  currencyShocks,
  groupHeadlines,
  weekAhead,
} from "@/lib/newsNow";
import { useNow } from "@/lib/useNow";
import { HeadlineGroups } from "./news/HeadlineGroups";
import { MarketNow } from "./news/MarketNow";
import { WeekAhead } from "./news/WeekAhead";
import { pairLabel, shortDateTime } from "@/lib/plainEnglish";
import { SessionNotice, useSession } from "@/lib/session";
import { useApi } from "@/lib/useApi";
import {
  PAIRS,
  CURRENCIES,
  impactColor,
  formatMetricNumber,
  isCompletelyEmpty,
} from "./news/helpers";
import { DirectionalBar, ShockCard, RecentAlertsCard } from "./news/PairDetail";

export function NewsPage() {
  const navigate = useNavigate();
  const { active: hasSession } = useSession();

  const [symbol, setSymbol] = useState<string>("EURUSD");
  const [calendarCurrency, setCalendarCurrency] = useState<string>("");
  const [newsCurrency, setNewsCurrency] = useState<string>("");
  const [newsSeverity, setNewsSeverity] = useState<string>("");
  const [version, setVersion] = useState(0);

  const [refreshBusy, setRefreshBusy] = useState(false);
  const [refreshFeedback, setRefreshFeedback] = useState<{
    jobId: string;
  } | null>(null);
  const [refreshError, setRefreshError] = useState<string | null>(null);

  const [importOpen, setImportOpen] = useState(false);
  const [importSuccess, setImportSuccess] = useState<number | null>(null);

  // Read-only context from the shell: which pairs the desk trades and how long it pauses for news.
  const shell = useOutletContext<ShellContext | undefined>();
  const allowedField = shell?.riskSettings?.fields.find(
    (f) => f.path === "allowed_pairs",
  )?.value;
  const allowedPairs = Array.isArray(allowedField)
    ? allowedField.map(String)
    : [];
  const watched = allowedPairs.length > 0 ? allowedPairs : [symbol];
  const numberField = (path: string, fallback: number) => {
    const v = shell?.riskSettings?.fields.find((f) => f.path === path)?.value;
    return typeof v === "number" || typeof v === "string"
      ? Number(v)
      : fallback;
  };
  const impactField = shell?.riskSettings?.fields.find(
    (f) => f.path === "news_blackout.impact",
  )?.value;
  const rule: BlackoutRule = {
    impact:
      impactField === "low" || impactField === "high" ? impactField : "medium",
    minutesBefore: numberField("news_blackout.minutes_before", 30),
    minutesAfter: numberField("news_blackout.minutes_after", 30),
  };
  const now = useNow(30_000);
  const allSummaries = useApi(
    () => Promise.all(watched.map((p) => api.intelligenceSummary(p))),
    `intel-all:${watched.join(",")}:${version}`,
  );
  const weekApi = useApi(
    () => api.intelligenceCalendar({ days_ahead: 7, days_back: 1 }),
    `intel-week:${version}`,
  );

  const summaryApi = useApi(
    () => api.intelligenceSummary(symbol),
    `intel-summary:${symbol}:${version}`,
  );
  const calendarApi = useApi(
    () => api.intelligenceCalendar({ currency: calendarCurrency || undefined }),
    `intel-calendar:${calendarCurrency}:${version}`,
  );
  const newsApi = useApi(
    () =>
      api.intelligenceNews({
        currency: newsCurrency || undefined,
        severity: newsSeverity || undefined,
      }),
    `intel-news:${newsCurrency}:${newsSeverity}:${version}`,
  );

  const handleRefreshFeeds = async () => {
    setRefreshBusy(true);
    setRefreshError(null);
    setRefreshFeedback(null);
    try {
      const job = await api.refreshIntelligence();
      setRefreshFeedback({ jobId: job.id });
      notifications.show({
        color: "indigo",
        title: "Feed refresh started",
        message:
          "Fetching official news, policy rates, and CFTC positioning in the background.",
      });
    } catch (e) {
      setRefreshError(e instanceof Error ? e.message : String(e));
    } finally {
      setRefreshBusy(false);
    }
  };

  const showGlobalEmpty =
    summaryApi.state.status === "ready" &&
    isCompletelyEmpty(summaryApi.state.data) &&
    (calendarApi.state.status !== "ready" ||
      calendarApi.state.data.events.length === 0) &&
    (newsApi.state.status !== "ready" || newsApi.state.data.items.length === 0);

  return (
    <Stack gap="lg">
      <PageHeader
        title="News & Macro"
        description="What the news is doing to each currency right now, what is scheduled this week, and the official central-bank headlines."
        actions={
          <Group gap="xs" wrap="wrap">
            <NativeSelect
              aria-label="Pair for shock and macro view"
              value={symbol}
              data={(allowedPairs.length > 0 ? allowedPairs : [...PAIRS]).map(
                (p) => ({ value: p, label: pairLabel(p) }),
              )}
              onChange={(e) => {
                setSymbol(e.currentTarget.value);
              }}
            />
            <Button
              variant="light"
              leftSection={<IconUpload size={16} />}
              disabled={!hasSession}
              onClick={() => {
                setImportOpen(true);
              }}
            >
              Import calendar
            </Button>
            <Button
              leftSection={<IconRefresh size={16} />}
              loading={refreshBusy}
              disabled={!hasSession}
              onClick={() => {
                void handleRefreshFeeds();
              }}
            >
              Refresh feeds
            </Button>
          </Group>
        }
      />

      <SessionNotice />

      {refreshFeedback && (
        <Alert
          color="indigo"
          variant="light"
          icon={<IconRefresh size={18} />}
          role="status"
        >
          <Group justify="space-between" wrap="wrap" gap="xs">
            <Text size="sm">
              <strong>Feed refresh started</strong> (job {refreshFeedback.jobId}
              ). Refreshing official news, policy rates, and positioning in the
              background.
            </Text>
            <Button
              size="compact-xs"
              variant="subtle"
              onClick={() => {
                void navigate("/results?tab=activity");
              }}
            >
              View activity
            </Button>
          </Group>
        </Alert>
      )}

      {refreshError && (
        <ErrorNote
          message={refreshError}
          hint="Make sure you are signed in and the dashboard server is running."
        />
      )}

      {importSuccess !== null && (
        <Alert
          color="teal"
          variant="light"
          icon={<IconCheck size={18} />}
          withCloseButton
          onClose={() => {
            setImportSuccess(null);
          }}
        >
          Imported {importSuccess} calendar{" "}
          {importSuccess === 1 ? "event" : "events"}.
        </Alert>
      )}

      {showGlobalEmpty ? (
        <Empty title="No intelligence data yet">
          Press <strong>Refresh feeds</strong> to fetch official central-bank
          news, policy rates, and CFTC positioning, or press{" "}
          <strong>Import calendar</strong> to load upcoming economic releases.
        </Empty>
      ) : (
        <>
          <Loaded state={allSummaries.state}>
            {(summaries) => (
              <MarketNow
                shocks={currencyShocks(summaries)}
                windows={blackoutWindows(
                  weekApi.state.status === "ready"
                    ? weekApi.state.data.events
                    : [],
                  now,
                  rule,
                )}
                now={now}
              />
            )}
          </Loaded>
          {weekApi.state.status === "ready" && (
            <WeekAhead
              days={weekAhead(weekApi.state.data.events, now)}
              now={now}
            />
          )}

          {/* Shock & Macro Summary */}
          <Loaded state={summaryApi.state}>
            {(summary) => {
              const snap = summary.snapshot;
              return (
                <Stack gap="md">
                  <SimpleGrid cols={{ base: 1, sm: 2 }} spacing="md">
                    <ShockCard
                      shock={snap.base_shock}
                      inBlackout={snap.base_blackout}
                    />
                    <ShockCard
                      shock={snap.quote_shock}
                      inBlackout={snap.quote_blackout}
                    />
                  </SimpleGrid>

                  <RecentAlertsCard alerts={summary.recent_alerts} />

                  <Card withBorder p="md" data-testid="macro-bias-panel">
                    <Stack gap="sm">
                      <Group justify="space-between" wrap="wrap">
                        <Group gap="xs">
                          <IconShieldCheck size={18} />
                          <Text fw={600} size="md">
                            Macro bias ({pairLabel(summary.symbol)})
                          </Text>
                        </Group>
                        <Text size="xs" c="dimmed">
                          -1 favours {snap.quote_shock.currency} · +1 favours{" "}
                          {snap.base_shock.currency}
                        </Text>
                      </Group>
                      <Divider />
                      <SimpleGrid cols={{ base: 1, sm: 2 }} spacing="md">
                        <DirectionalBar
                          label="Rate differential"
                          score={snap.rate_score}
                          detail={
                            snap.rate_diff_pct !== null
                              ? `${snap.rate_diff_pct >= 0 ? "+" : ""}${snap.rate_diff_pct.toFixed(2)}%`
                              : "No rate data"
                          }
                        />
                        <DirectionalBar
                          label="News tone"
                          score={snap.news_score}
                          detail={`${snap.headline_count} ${snap.headline_count === 1 ? "headline" : "headlines"}`}
                        />
                        <DirectionalBar
                          label="Calendar surprise"
                          score={snap.calendar_score}
                        />
                        <DirectionalBar
                          label="CFTC positioning"
                          score={snap.positioning_score}
                        />
                        <DirectionalBar
                          label="Risk mood"
                          score={snap.risk_mood_score}
                        />
                      </SimpleGrid>
                    </Stack>
                  </Card>
                </Stack>
              );
            }}
          </Loaded>

          {/* Upcoming Economic Calendar */}
          <Card withBorder p="md" data-testid="calendar-section">
            <Stack gap="sm">
              <Group
                justify="space-between"
                align="center"
                wrap="wrap"
                gap="sm"
              >
                <Group gap="xs">
                  <IconCalendarEvent size={18} />
                  <Title order={4}>Economic calendar</Title>
                </Group>
                <NativeSelect
                  aria-label="Filter calendar by currency"
                  size="xs"
                  value={calendarCurrency}
                  data={CURRENCIES.map((c) => ({
                    value: c,
                    label: c === "" ? "All currencies" : c,
                  }))}
                  onChange={(e) => {
                    setCalendarCurrency(e.currentTarget.value);
                  }}
                />
              </Group>

              <Loaded state={calendarApi.state}>
                {(cal) =>
                  cal.events.length === 0 ? (
                    <Text size="sm" c="dimmed" py="sm">
                      No upcoming calendar events match this filter. Use Import
                      calendar above to add release schedules.
                    </Text>
                  ) : (
                    <Table.ScrollContainer minWidth={640}>
                      <Table striped highlightOnHover verticalSpacing="xs">
                        <Table.Thead>
                          <Table.Tr>
                            <Table.Th>Time (UTC)</Table.Th>
                            <Table.Th>Currency</Table.Th>
                            <Table.Th>Impact</Table.Th>
                            <Table.Th>Event</Table.Th>
                            <Table.Th>Actual</Table.Th>
                            <Table.Th>Forecast</Table.Th>
                            <Table.Th>Previous</Table.Th>
                          </Table.Tr>
                        </Table.Thead>
                        <Table.Tbody>
                          {cal.events.map((ev) => (
                            <Table.Tr key={ev.event_id}>
                              <Table.Td>
                                <Text
                                  size="xs"
                                  style={{ whiteSpace: "nowrap" }}
                                >
                                  {shortDateTime(ev.scheduled_at)} UTC
                                </Text>
                              </Table.Td>
                              <Table.Td>
                                <Badge size="sm" variant="light">
                                  {ev.currency}
                                </Badge>
                              </Table.Td>
                              <Table.Td>
                                <Badge
                                  size="sm"
                                  variant="light"
                                  color={impactColor(ev.impact)}
                                >
                                  {ev.impact}
                                </Badge>
                              </Table.Td>
                              <Table.Td>
                                <Group gap="xs" wrap="wrap">
                                  <Text size="sm" fw={500}>
                                    {ev.title}
                                  </Text>
                                  {ev.in_blackout && (
                                    <Badge
                                      size="xs"
                                      color="red"
                                      variant="filled"
                                    >
                                      BLACKOUT
                                    </Badge>
                                  )}
                                </Group>
                              </Table.Td>
                              <Table.Td>
                                <Text size="sm">
                                  {formatMetricNumber(ev.actual, ev.unit)}
                                </Text>
                              </Table.Td>
                              <Table.Td>
                                <Text size="sm" c="dimmed">
                                  {formatMetricNumber(ev.forecast, ev.unit)}
                                </Text>
                              </Table.Td>
                              <Table.Td>
                                <Text size="sm" c="dimmed">
                                  {formatMetricNumber(ev.previous, ev.unit)}
                                </Text>
                              </Table.Td>
                            </Table.Tr>
                          ))}
                        </Table.Tbody>
                      </Table>
                    </Table.ScrollContainer>
                  )
                }
              </Loaded>
            </Stack>
          </Card>

          {/* Headlines Feed */}
          <Card withBorder p="md" data-testid="headlines-section">
            <Stack gap="sm">
              <Group
                justify="space-between"
                align="center"
                wrap="wrap"
                gap="sm"
              >
                <Group gap="xs">
                  <IconNews size={18} />
                  <Title order={4}>Headlines</Title>
                </Group>
                <Group gap="xs">
                  <NativeSelect
                    aria-label="Filter headlines by currency"
                    size="xs"
                    value={newsCurrency}
                    data={CURRENCIES.map((c) => ({
                      value: c,
                      label: c === "" ? "All currencies" : c,
                    }))}
                    onChange={(e) => {
                      setNewsCurrency(e.currentTarget.value);
                    }}
                  />
                  <NativeSelect
                    aria-label="Filter headlines by severity"
                    size="xs"
                    value={newsSeverity}
                    data={[
                      { value: "", label: "All severities" },
                      { value: "normal", label: "Normal" },
                      { value: "elevated", label: "Elevated" },
                      { value: "severe", label: "Severe" },
                    ]}
                    onChange={(e) => {
                      setNewsSeverity(e.currentTarget.value);
                    }}
                  />
                </Group>
              </Group>

              <Loaded state={newsApi.state}>
                {(news) =>
                  news.items.length === 0 ? (
                    <Text size="sm" c="dimmed" py="sm">
                      No headlines match these filters. Press Refresh feeds to
                      check for new releases.
                    </Text>
                  ) : (
                    <HeadlineGroups groups={groupHeadlines(news.items)} />
                  )
                }
              </Loaded>
            </Stack>
          </Card>
        </>
      )}

      {importOpen && (
        <ImportCalendarModal
          onClose={() => {
            setImportOpen(false);
          }}
          onImported={(saved) => {
            setImportSuccess(saved);
            setImportOpen(false);
            setVersion((v) => v + 1);
          }}
        />
      )}
    </Stack>
  );
}
