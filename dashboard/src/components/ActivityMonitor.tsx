import { Badge, Button, Divider, Group, Indicator, Popover, Progress, Stack, Text } from "@mantine/core";
import { notifications } from "@mantine/notifications";
import { IconActivity, IconCheck, IconX } from "@tabler/icons-react";
import { useEffect, useRef } from "react";
import { useNavigate } from "react-router-dom";
import { api } from "../api/client";
import { ACTIVE_STATUSES, type AccountMode, type Job } from "../api/types";
import { runWords } from "../lib/mode";
import { useApi } from "../lib/useApi";

const JOB_NAMES: Record<Exclude<Job["kind"], "replay">, string> = {
  data_fetch: "Market data download",
  data_import: "Market data import",
  rebuild_bars: "Price bar repair",
  strategy_validate: "Strategy check",
  backtest: "History test",
  intelligence_refresh: "News & macro refresh",
};

/** What a job is called on screen. A replay is a "practice run" on demo and a "simulation" when Live. */
export function jobName(kind: Job["kind"], mode: AccountMode | null): string {
  return kind === "replay" ? runWords(mode).title : JOB_NAMES[kind];
}

export const isJobActive = (job: Job): boolean => ACTIVE_STATUSES.includes(job.status);

function jobStatusText(job: Job): string {
  switch (job.status) {
    case "queued":
      return "Waiting to start";
    case "running":
      return "Working…";
    case "done":
      return "Finished";
    case "failed":
      return "Stopped with an error";
    case "cancelled":
      return "Cancelled";
  }
}

/** Top-bar badge showing background tasks, plus toast notices when a task finishes or fails. */
export function ActivityBadge({ mode }: { mode: AccountMode | null }) {
  const navigate = useNavigate();
  const prevStatus = useRef<Map<string, Job["status"]>>(new Map());
  const { state } = useApi(
    () => api.jobs(10),
    "header-jobs",
    (jobs) => (jobs.some(isJobActive) ? 2000 : 12000),
  );

  const jobs = state.status === "ready" ? state.data : [];
  const active = jobs.filter(isJobActive);

  useEffect(() => {
    if (state.status !== "ready") return;
    const seen = prevStatus.current;
    const firstLoad = seen.size === 0;
    for (const job of state.data) {
      const before = seen.get(job.id);
      if (!firstLoad && before !== undefined && before !== job.status) {
        if (job.status === "done") {
          notifications.show({
            color: "teal",
            icon: <IconCheck size={16} />,
            title: `${jobName(job.kind, mode)} finished`,
            message: "Open Results to see what happened.",
          });
        } else if (job.status === "failed") {
          notifications.show({
            color: "red",
            icon: <IconX size={16} />,
            title: `${jobName(job.kind, mode)} stopped`,
            message: job.error ?? "Open Results → Activity to see what went wrong.",
          });
        }
      }
      seen.set(job.id, job.status);
    }
  }, [state, mode]);

  return (
    <Popover width={320} position="bottom-end" shadow="md" withArrow>
      <Popover.Target>
        <Indicator disabled={active.length === 0} processing color="indigo" size={9} offset={3}>
          <Button
            variant="subtle"
            color="gray"
            size="xs"
            leftSection={<IconActivity size={16} />}
            aria-label={active.length > 0 ? `${active.length} running tasks` : "Recent activity"}
          >
            {active.length > 0 ? `${active.length} running` : "Activity"}
          </Button>
        </Indicator>
      </Popover.Target>
      <Popover.Dropdown>
        <Stack gap="xs">
          <Group justify="space-between">
            <Text fw={600} size="sm">
              Background tasks
            </Text>
            <Button
              variant="subtle"
              size="compact-xs"
              onClick={() => {
                void navigate("/results?tab=activity");
              }}
            >
              View all
            </Button>
          </Group>
          <Divider />
          {jobs.length === 0 ? (
            <Text size="xs" c="dimmed">
              No background tasks yet.
            </Text>
          ) : (
            jobs.slice(0, 4).map((job) => (
              <Stack key={job.id} gap={4}>
                <Group justify="space-between" wrap="nowrap">
                  <Text size="xs" fw={500} truncate>
                    {jobName(job.kind, mode)}
                  </Text>
                  <Badge
                    size="xs"
                    variant="light"
                    color={
                      job.status === "done"
                        ? "teal"
                        : job.status === "failed"
                          ? "red"
                          : isJobActive(job)
                            ? "indigo"
                            : "gray"
                    }
                  >
                    {jobStatusText(job)}
                  </Badge>
                </Group>
                {isJobActive(job) && (
                  <Progress
                    value={job.progress !== null && job.progress !== undefined ? job.progress * 100 : 100}
                    animated={job.progress === null || job.progress === undefined}
                    size="xs"
                  />
                )}
              </Stack>
            ))
          )}
        </Stack>
      </Popover.Dropdown>
    </Popover>
  );
}
