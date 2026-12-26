import {
  Alert,
  Badge,
  Button,
  Card,
  Group,
  Progress,
  Stack,
  Text,
} from "@mantine/core";
import { IconX } from "@tabler/icons-react";
import { useNavigate, useOutletContext } from "react-router-dom";
import { api } from "@/api/client";
import type { Job } from "@/types/api";
import { isJobActive, jobName } from "@/utils/jobNames";
import { runWords } from "@/utils/mode";
import type { ShellContext } from "@/types/shell";
import { Empty, Loaded } from "@/components/States";
import { plainJobError, reportIdFromPath, shortDateTime } from "@/utils/plainEnglish";
import { useSession } from "@/providers/session";
import { useApi } from "@/hooks/useApi";
import { jobSummaryText } from "@/features/results/utils/resultSummaries";

export function ActivityTab() {
  const navigate = useNavigate();
  const { mode } = useOutletContext<ShellContext>();
  const { active: hasSession } = useSession();
  const { state, reload } = useApi(
    () => api.jobs(30),
    "results-activity",
    (jobs) => (jobs.some(isJobActive) ? 2000 : null),
  );

  const cancel = async (id: string) => {
    try {
      await api.cancelJob(id);
      reload();
    } catch {
      // handled visually on next refresh
    }
  };

  return (
    <Loaded state={state}>
      {(jobs: Job[]) =>
        jobs.length === 0 ? (
          <Empty
            title="No background tasks yet"
            actionLabel="Go to Strategies"
            onAction={() => {
              void navigate("/strategies");
            }}
          >
            Downloads, history tests, and {runWords(mode).lowerPlural} show up
            here while they work and after they finish.
          </Empty>
        ) : (
          <Stack gap="sm">
            {jobs.map((job) => {
              const summary = jobSummaryText(job);
              const firstBacktest =
                job.result?.kind === "backtest"
                  ? job.result.runs[0]
                  : undefined;
              const reportId = firstBacktest
                ? reportIdFromPath(firstBacktest.report_json)
                : null;
              const friendlyError = job.error ? plainJobError(job.error) : null;

              return (
                <Card key={job.id} p="md">
                  <Stack gap="xs">
                    <Group justify="space-between" wrap="wrap" gap="xs">
                      <Stack gap={2}>
                        <Group gap="xs">
                          <Text fw={600} size="sm">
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
                            {job.status === "done"
                              ? "Finished"
                              : job.status === "failed"
                                ? "Error"
                                : isJobActive(job)
                                  ? "Running"
                                  : job.status}
                          </Badge>
                        </Group>
                        {summary && (
                          <Text size="xs" c="dimmed">
                            {summary}
                          </Text>
                        )}
                      </Stack>
                      <Group gap="xs">
                        <Text size="xs" c="dimmed">
                          {shortDateTime(job.created_at)}
                        </Text>
                        {isJobActive(job) && (
                          <Button
                            size="compact-xs"
                            variant="subtle"
                            color="red"
                            leftSection={<IconX size={12} />}
                            disabled={!hasSession || job.cancel_requested}
                            onClick={() => {
                              void cancel(job.id);
                            }}
                          >
                            Stop
                          </Button>
                        )}
                        {reportId && (
                          <Button
                            size="compact-xs"
                            variant="light"
                            onClick={() => {
                              void navigate(
                                `/results?source=report&report=${encodeURIComponent(reportId)}`,
                              );
                            }}
                          >
                            Open result
                          </Button>
                        )}
                        {job.result?.kind === "replay" && (
                          <Button
                            size="compact-xs"
                            variant="light"
                            onClick={() => {
                              void navigate(
                                `/results?source=run&run=${encodeURIComponent(job.result?.kind === "replay" ? job.result.run_id : "")}`,
                              );
                            }}
                          >
                            Open result
                          </Button>
                        )}
                      </Group>
                    </Group>
                    {isJobActive(job) && (
                      <Progress
                        value={
                          job.progress !== null && job.progress !== undefined
                            ? job.progress * 100
                            : 100
                        }
                        animated={
                          job.progress === null || job.progress === undefined
                        }
                        size="sm"
                      />
                    )}
                    {friendlyError && (
                      <Alert color="red" variant="light" p="xs">
                        <Group
                          justify="space-between"
                          align="center"
                          wrap="wrap"
                          gap="xs"
                        >
                          <Stack gap={2}>
                            <Text size="xs" fw={500}>
                              {friendlyError.message}
                            </Text>
                            {friendlyError.whatToDo && (
                              <Text size="xs" c="dimmed">
                                What to do: {friendlyError.whatToDo}
                              </Text>
                            )}
                          </Stack>
                          {friendlyError.actionLabel &&
                            friendlyError.actionTo && (
                              <Button
                                size="compact-xs"
                                variant="light"
                                color="red"
                                onClick={() => {
                                  if (friendlyError.actionTo)
                                    void navigate(friendlyError.actionTo);
                                }}
                              >
                                {friendlyError.actionLabel}
                              </Button>
                            )}
                        </Group>
                      </Alert>
                    )}
                  </Stack>
                </Card>
              );
            })}
          </Stack>
        )
      }
    </Loaded>
  );
}
