import { Alert, Button, Card, Group, List, Stack, Text, Title } from "@mantine/core";
import { IconBell } from "@tabler/icons-react";
import { useCallback, useEffect, useState } from "react";
import { api } from "@/api/client";
import type { AlertStatus } from "@/types/alerts";
import { utcLabel } from "@/utils/utcLabel";

const TRIGGERS = [
  "a desk halts",
  "a strategy is auto-paused",
  "a data hold starts or lifts",
  "the desk engages the crypto kill switch",
];

type TestResult = { ok: boolean; message: string } | null;

export function AlertsCard({ hasSession }: { hasSession: boolean }) {
  const [status, setStatus] = useState<AlertStatus | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<TestResult>(null);

  const load = useCallback(() => {
    api.getAlertStatus().then(
      (s) => {
        setStatus(s);
        setLoadError(null);
      },
      (e: unknown) => {
        setLoadError(e instanceof Error ? e.message : String(e));
      },
    );
  }, []);
  useEffect(load, [load]);

  const sendTest = async () => {
    setBusy(true);
    setResult(null);
    try {
      const s = await api.sendTestAlert();
      setStatus(s);
      setResult(
        s.last_error
          ? { ok: false, message: `Test alert failed: ${s.last_error}` }
          : { ok: true, message: "Test alert sent. Check your Telegram chat." },
      );
    } catch (e) {
      setResult({
        ok: false,
        message: `Test alert failed: ${e instanceof Error ? e.message : String(e)}`,
      });
    } finally {
      setBusy(false);
    }
  };

  const on = status?.configured === true;
  return (
    <Card data-testid="alerts-card">
      <Stack gap="sm">
        <Group gap="xs">
          <IconBell size={18} />
          <Title order={4}>Alerts</Title>
        </Group>
        {loadError && (
          <Alert color="orange" variant="light" role="status">
            Could not read the alert status: {loadError}
          </Alert>
        )}
        {status && (
          <Text size="sm" fw={600}>
            {on
              ? "Telegram alerts: on"
              : "Telegram alerts: off: add TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID to the .env file and restart the server"}
          </Text>
        )}
        <Text size="sm" c="dimmed">
          The desk sends you a message when:
        </Text>
        <List size="sm" c="dimmed">
          {TRIGGERS.map((t) => (
            <List.Item key={t}>{t}</List.Item>
          ))}
        </List>
        {status && (
          <Text size="xs" c="dimmed">
            Last sent: {status.last_sent_at ? utcLabel(status.last_sent_at) : "never"}
          </Text>
        )}
        {status?.last_error && (
          <Alert color="orange" variant="light" role="status">
            Last error: {status.last_error}
          </Alert>
        )}
        <Group>
          <Button
            size="xs"
            variant="default"
            loading={busy}
            disabled={!on || !hasSession}
            onClick={() => {
              void sendTest();
            }}
          >
            Send test alert
          </Button>
        </Group>
        {result && (
          <Alert color={result.ok ? "teal" : "red"} variant="light" role="status">
            {result.message}
          </Alert>
        )}
      </Stack>
    </Card>
  );
}
