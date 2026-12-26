import { HelpTip } from "@/components/HelpTip";
import { plainDate } from "@/lib/plainEnglish";
import { PageHeader } from "../components/ui/Layout";
import {
  Accordion,
  Alert,
  Badge,
  Button,
  Card,
  Divider,
  Group,
  Progress,
  Stack,
  Text,
  TextInput,
} from "@mantine/core";
import { notifications } from "@mantine/notifications";
import {
  IconAlertTriangle,
  IconCheck,
  IconClock,
  IconDownload,
  IconLock,
  IconRefresh,
  IconUpload,
} from "@tabler/icons-react";
import { useRef, useState } from "react";
import { api } from "../api/client";
import type { DataStatus, Job } from "../api/types";
import { isJobActive } from "../components/ActivityMonitor";
import { ErrorNote, Loaded } from "../components/States";
import { pairLabel, shortDate } from "../lib/plainEnglish";
import { SessionNotice, useSession } from "../lib/session";
import { useApi } from "../lib/useApi";

const DEFAULT_PAIRS = ["EURUSD", "GBPUSD", "AUDUSD", "USDJPY"];

function defaultRange(): { start: string; end: string } {
  const end = new Date();
  end.setUTCDate(end.getUTCDate() - 1);
  const start = new Date(end);
  start.setUTCFullYear(start.getUTCFullYear() - 1);
  return {
    start: start.toISOString().slice(0, 10),
    end: end.toISOString().slice(0, 10),
  };
}

function PairRow({
  symbol,
  customStart,
  customEnd,
  activeJob,
  onStarted,
}: {
  symbol: string;
  customStart: string;
  customEnd: string;
  activeJob: Job | undefined;
  onStarted: () => void;
}) {
  const { active: hasSession } = useSession();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  const { state } = useApi(
    () => api.dataStatus(symbol),
    `market-data:${symbol}:${activeJob?.id ?? "idle"}`,
    activeJob ? 4000 : undefined,
  );

  const updatePair = async (status: DataStatus | null) => {
    setBusy(true);
    setError(null);
    try {
      const range = defaultRange();
      const m1 = status?.timeframes.find((t) => t.timeframe === "M1");
      const fetchStart =
        customStart ||
        (m1?.last_time ? m1.last_time.slice(0, 10) : range.start);
      const fetchEnd = customEnd || range.end;
      await api.startJob({
        kind: "data_fetch",
        params: { symbol, start: fetchStart, end: fetchEnd },
      });
      if (status && status.days_needing_rebuild.length > 0) {
        notifications.show({
          color: "indigo",
          title: `Updating ${pairLabel(symbol)}`,
          message:
            "Downloading missing prices and preparing hourly bars automatically.",
        });
      } else {
        notifications.show({
          color: "indigo",
          title: `Updating ${pairLabel(symbol)}`,
          message: `Downloading from ${fetchStart} to ${fetchEnd}.`,
        });
      }
      onStarted();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  const repairBars = async () => {
    setBusy(true);
    setError(null);
    try {
      await api.startJob({ kind: "rebuild_bars", params: { symbol } });
      notifications.show({
        color: "indigo",
        title: `Repairing ${pairLabel(symbol)}`,
        message: "Rebuilding price bars from your stored minutes.",
      });
      onStarted();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  const importFiles = async (files: FileList | null) => {
    if (!files || files.length === 0) return;
    setBusy(true);
    setError(null);
    const batchId = `${symbol.toLowerCase()}_${Date.now().toString(36)}`;
    try {
      for (const file of Array.from(files)) {
        await api.stageImportFile(batchId, file);
      }
      await api.startJob({
        kind: "data_import",
        params: { symbol, csv_format: "histdata", batch_id: batchId },
      });
      notifications.show({
        color: "indigo",
        title: `Importing ${pairLabel(symbol)}`,
        message: `Importing ${files.length} file${files.length === 1 ? "" : "s"} and building bars automatically.`,
      });
      onStarted();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
      if (fileInputRef.current) fileInputRef.current.value = "";
    }
  };

  const isThisRunning = activeJob !== undefined;

  return (
    <Card p="md">
      <Stack gap="sm">
        <Group justify="space-between" align="center" wrap="wrap" gap="md">
          <Stack gap={4}>
            <Group gap="xs">
              <Text fw={700} size="md">
                {pairLabel(symbol)}
              </Text>
              {state.status === "ready" &&
                (() => {
                  const d = state.data;
                  const m1 = d.timeframes.find((t) => t.bars > 0);
                  const needsRepair = d.days_needing_rebuild.length > 0;
                  if (!m1) {
                    return (
                      <Badge color="gray" variant="light">
                        No data yet
                      </Badge>
                    );
                  }
                  if (needsRepair) {
                    return (
                      <Badge
                        color="yellow"
                        variant="light"
                        leftSection={<IconAlertTriangle size={12} />}
                      >
                        {d.days_needing_rebuild.length} days need repair
                      </Badge>
                    );
                  }
                  return (
                    <Badge
                      color="teal"
                      variant="light"
                      leftSection={<IconCheck size={12} />}
                    >
                      Ready
                    </Badge>
                  );
                })()}
            </Group>

            <Loaded state={state}>
              {(data) => {
                const stored =
                  data.timeframes.find(
                    (t) => t.timeframe === "M1" && t.bars > 0,
                  ) ?? data.timeframes.find((t) => t.bars > 0);
                if (!stored) {
                  return (
                    <Text size="sm" c="dimmed">
                      No price history downloaded yet. Press Update to get
                      started.
                    </Text>
                  );
                }
                const from = shortDate(stored.first_time);
                const to = shortDate(stored.last_time);
                return (
                  <Text size="sm" c="dimmed">
                    {pairLabel(symbol)}: {from} to {to}
                    {data.days_needing_rebuild.length === 0
                      ? " ✓"
                      : ` — ${data.days_needing_rebuild.length} days need repairing`}
                  </Text>
                );
              }}
            </Loaded>
          </Stack>

          <Group gap="xs">
            <input
              ref={fileInputRef}
              type="file"
              multiple
              accept=".zip,.csv"
              style={{ display: "none" }}
              onChange={(e) => {
                void importFiles(e.target.files);
              }}
            />
            {state.status === "ready" &&
              state.data.days_needing_rebuild.length > 0 && (
                <Button
                  variant="light"
                  color="yellow"
                  size="sm"
                  leftSection={<IconRefresh size={16} />}
                  loading={busy}
                  disabled={!hasSession || isThisRunning}
                  onClick={() => {
                    void repairBars();
                  }}
                >
                  Repair
                </Button>
              )}
            <Button
              variant="light"
              size="sm"
              leftSection={<IconUpload size={16} />}
              loading={busy}
              disabled={!hasSession || isThisRunning}
              onClick={() => {
                fileInputRef.current?.click();
              }}
            >
              Import ZIP / CSV
            </Button>
            <Button
              size="sm"
              leftSection={<IconDownload size={16} />}
              loading={busy}
              disabled={!hasSession || isThisRunning}
              onClick={() => {
                void updatePair(state.status === "ready" ? state.data : null);
              }}
            >
              Update
            </Button>
          </Group>
        </Group>

        {isThisRunning && (
          <Stack gap={4}>
            <Text size="xs" c="dimmed">
              Updating in the background…
            </Text>
            <Progress
              value={
                activeJob.progress !== null && activeJob.progress !== undefined
                  ? activeJob.progress * 100
                  : 100
              }
              animated={
                activeJob.progress === null || activeJob.progress === undefined
              }
              size="sm"
            />
          </Stack>
        )}

        {error && (
          <ErrorNote
            message={error}
            hint="Make sure you are signed in and no other download is running."
          />
        )}
      </Stack>
    </Card>
  );
}

export function DataPage() {
  const [version, setVersion] = useState(0);
  const [customStart, setCustomStart] = useState("");
  const [customEnd, setCustomEnd] = useState("");

  const settingsApi = useApi(api.riskSettings, "data-settings");
  const splitApi = useApi(api.researchSplit, "research-split");
  const jobsApi = useApi(
    () => api.jobs(10),
    `market-data-jobs:${version}`,
    (jobs) => (jobs.some(isJobActive) ? 2000 : null),
  );

  const pairs =
    settingsApi.state.status === "ready" &&
    settingsApi.state.data.available_pairs.length > 0
      ? settingsApi.state.data.available_pairs
      : DEFAULT_PAIRS;

  const activeJobs =
    jobsApi.state.status === "ready"
      ? jobsApi.state.data.filter(isJobActive)
      : [];

  return (
    <Stack gap="lg">
      <PageHeader
        title="Market data"
        description="Price history used for testing and replays of the desk. Press Update to fetch what is missing and keep bars in sync automatically."
      />

      <SessionNotice />

      <Alert
        color="indigo"
        variant="light"
        icon={<IconClock size={18} />}
        data-testid="import-tip"
      >
        <Group gap={6} wrap="nowrap" align="flex-start">
          <Text size="sm">
            Need years of prices in one go? Download the free yearly price files
            from HistData.com (a free price-history website), then press Import
            ZIP / CSV on a pair below. You can pick several files at once.
          </Text>
          <HelpTip text="Update downloads what is missing by itself but can take about an hour for ten years. Importing files you already downloaded is much faster." />
        </Group>
      </Alert>

      {splitApi.state.status === "ready" && splitApi.state.data && (
        <Alert
          color="teal"
          variant="light"
          icon={<IconLock size={18} />}
          data-testid="locked-test-note"
        >
          <Group gap={6} wrap="nowrap" align="flex-start">
            <Text size="sm">
              A fair final check: prices from{" "}
              <strong>
                {plainDate(splitApi.state.data.train_start)} to{" "}
                {plainDate(splitApi.state.data.train_end)}
              </strong>{" "}
              are for building and tuning strategies. Prices from{" "}
              <strong>
                {plainDate(splitApi.state.data.locked_test_start)} to{" "}
                {plainDate(splitApi.state.data.locked_test_end)}
              </strong>{" "}
              are locked away for one honest final test. Tests warn you
              automatically if they touch the locked part.
            </Text>
            <HelpTip text="A strategy tuned on the same prices it is judged on looks better than it really is. Keeping a final stretch untouched shows how it does on prices it has never seen." />
          </Group>
        </Alert>
      )}

      <Stack gap="sm">
        {pairs.map((symbol) => {
          const matching = activeJobs.find(
            (j) =>
              (j.kind === "data_fetch" ||
                j.kind === "data_import" ||
                j.kind === "rebuild_bars") &&
              JSON.stringify(j.params).includes(symbol),
          );
          return (
            <PairRow
              key={symbol}
              symbol={symbol}
              customStart={customStart}
              customEnd={customEnd}
              activeJob={matching}
              onStarted={() => {
                setVersion((n) => n + 1);
              }}
            />
          );
        })}
      </Stack>

      <Accordion variant="contained" radius="md">
        <Accordion.Item value="range">
          <Accordion.Control>Choose a custom date range</Accordion.Control>
          <Accordion.Panel>
            <Stack gap="sm">
              <Text size="xs" c="dimmed">
                Leave blank to automatically download only missing recent days
                (or the past year if a pair has no data yet).
              </Text>
              <Group grow>
                <TextInput
                  label="Start date"
                  type="date"
                  value={customStart}
                  onChange={(e) => {
                    setCustomStart(e.target.value);
                  }}
                />
                <TextInput
                  label="End date"
                  type="date"
                  value={customEnd}
                  onChange={(e) => {
                    setCustomEnd(e.target.value);
                  }}
                />
              </Group>
              {(customStart || customEnd) && (
                <Group justify="flex-end">
                  <Divider />
                  <Button
                    size="xs"
                    variant="subtle"
                    onClick={() => {
                      setCustomStart("");
                      setCustomEnd("");
                    }}
                  >
                    Reset to automatic
                  </Button>
                </Group>
              )}
            </Stack>
          </Accordion.Panel>
        </Accordion.Item>
      </Accordion>
    </Stack>
  );
}
