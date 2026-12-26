import {
  Alert,
  Button,
  Card,
  Group,
  Progress,
  Stack,
  Text,
  Title,
} from "@mantine/core";
import { notifications } from "@mantine/notifications";
import {
  IconArrowLeft,
  IconArrowRight,
  IconCheck,
  IconDownload,
} from "@tabler/icons-react";
import { useState } from "react";
import { api } from "@/api/client";
import { isJobActive } from "@/components/ActivityMonitor";
import { useApi } from "@/lib/useApi";

/** Step 3: download three months of EUR/USD so strategies have prices to test on. */
export function DataStep({
  hasSession,
  onBack,
  onNext,
}: {
  hasSession: boolean;
  onBack: () => void;
  onNext: () => void;
}) {
  const [downloadJobId, setDownloadJobId] = useState<string | null>(null);
  const [busyAction, setBusyAction] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);
  const dataStatus = useApi(() => api.dataStatus("EURUSD"), "wizard-eurusd");
  const jobsApi = useApi(
    () => api.jobs(5),
    `wizard-jobs:${downloadJobId ?? "none"}`,
    (jobs) => (jobs.some(isJobActive) ? 2000 : null),
  );
  const hasData =
    dataStatus.state.status === "ready" &&
    dataStatus.state.data.timeframes.some((t) => t.bars > 0);
  const runningDownload =
    jobsApi.state.status === "ready"
      ? jobsApi.state.data.find(
          (j) => j.kind === "data_fetch" && isJobActive(j),
        )
      : undefined;

  const startDownload = async () => {
    setBusyAction(true);
    setActionError(null);
    try {
      const end = new Date();
      end.setUTCDate(end.getUTCDate() - 1);
      const start = new Date(end);
      start.setUTCMonth(start.getUTCMonth() - 3);
      const job = await api.startJob({
        kind: "data_fetch",
        params: {
          symbol: "EURUSD",
          start: start.toISOString().slice(0, 10),
          end: end.toISOString().slice(0, 10),
        },
      });
      setDownloadJobId(job.id);
      notifications.show({
        color: "indigo",
        title: "Downloading EUR/USD",
        message: "You can continue to the next step while it finishes.",
      });
    } catch (e) {
      setActionError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusyAction(false);
    }
  };

  return (
    <>
      {actionError && (
        <Alert color="red" variant="light" role="alert">
          {actionError}
        </Alert>
      )}
      <Card>
        <Stack gap="lg">
          <Stack gap={4}>
            <Title order={3}>Download price history</Title>
            <Text size="sm" c="dimmed">
              Strategies need past EUR/USD prices to test on. Downloading 3
              months takes about a minute.
            </Text>
          </Stack>

          {hasData ? (
            <Alert
              color="teal"
              variant="light"
              icon={<IconCheck size={18} />}
              title="EUR/USD data is ready"
            >
              You already have price history stored. You can update it anytime
              from Market data.
            </Alert>
          ) : (
            <Alert
              color="indigo"
              variant="light"
              title="No EUR/USD price history yet"
            >
              Click Download to fetch the last 3 months of EUR/USD prices.
            </Alert>
          )}

          {runningDownload && (
            <Stack gap="xs">
              <Text size="sm" fw={500}>
                Downloading EUR/USD…
              </Text>
              <Progress
                value={
                  runningDownload.progress !== null &&
                  runningDownload.progress !== undefined
                    ? runningDownload.progress * 100
                    : 100
                }
                animated
                size="lg"
              />
            </Stack>
          )}

          <Group justify="space-between">
            <Button
              variant="subtle"
              leftSection={<IconArrowLeft size={16} />}
              onClick={() => {
                onBack();
              }}
            >
              Back
            </Button>
            <Group>
              <Button
                variant={hasData ? "light" : "filled"}
                size="md"
                leftSection={<IconDownload size={18} />}
                loading={busyAction}
                disabled={!hasSession || Boolean(runningDownload)}
                onClick={() => {
                  void startDownload();
                }}
              >
                Download
              </Button>
              <Button
                variant={hasData ? "filled" : "light"}
                size="md"
                rightSection={<IconArrowRight size={18} />}
                onClick={() => {
                  onNext();
                }}
              >
                Continue
              </Button>
            </Group>
          </Group>
        </Stack>
      </Card>
    </>
  );
}
