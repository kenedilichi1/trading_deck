import { RelativeTime } from "@/components/ui/Numbers";
import { PageHeader } from "@/components/ui/Layout";
import {
  Alert,
  Badge,
  Button,
  Card,
  Divider,
  Group,
  Modal,
  Stack,
  Text,
  TextInput,
  ThemeIcon,
  Title,
} from "@mantine/core";
import { notifications } from "@mantine/notifications";
import {
  IconAlertOctagon,
  IconCheck,
  IconHistory,
  IconLock,
  IconPlayerPlay,
  IconShieldCheck,
} from "@tabler/icons-react";
import { useState } from "react";
import { useOutletContext } from "react-router-dom";
import { api } from "@/api/client";
import type { ShellContext } from "@/types/shell";
import { Empty, Loaded } from "@/components/States";
import { runWords } from "@/utils/mode";
import { SessionNotice, useSession } from "@/providers/session";
import { useApi } from "@/hooks/useApi";
import { AlertsCard } from "@/features/safety/components/AlertsCard";
import { MarketKillSwitchesCard } from "@/features/safety/components/MarketKillSwitchesCard";

const CLEAR_WORD = "CLEAR";

export function SafetyPage() {
  const { run, reloadOverview, mode, cryptoStatus, reloadCryptoStatus } =
    useOutletContext<ShellContext>();
  const { active: hasSession } = useSession();
  const [dialog, setDialog] = useState<"stop" | "resume" | null>(null);
  const [reason, setReason] = useState("");
  const [word, setWord] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const systemApi = useApi(
    () => (run ? api.system(run) : Promise.resolve(null)),
    `safety:${run ?? "none"}`,
  );

  const engage = async () => {
    if (!run) return;
    setBusy(true);
    setError(null);
    try {
      await api.engageKillSwitch(run, reason.trim());
      setDialog(null);
      setReason("");
      systemApi.reload();
      reloadOverview();
      reloadCryptoStatus();
      notifications.show({
        color: "red",
        icon: <IconAlertOctagon size={16} />,
        title: "Trading stopped",
        message:
          "No new trades will be placed. Open trades keep their stop-loss.",
      });
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  const resume = async () => {
    if (!run || word !== CLEAR_WORD || reason.trim() === "") return;
    setBusy(true);
    setError(null);
    try {
      await api.clearKillSwitch(run, word, reason.trim());
      setDialog(null);
      setWord("");
      setReason("");
      systemApi.reload();
      reloadOverview();
      reloadCryptoStatus();
      notifications.show({
        color: "teal",
        icon: <IconCheck size={16} />,
        title: "Trading resumed",
        message: "The stop has been cleared and logged.",
      });
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  const close = () => {
    setDialog(null);
    setError(null);
    setReason("");
    setWord("");
  };

  return (
    <Stack gap="lg">
      <PageHeader
        title="Safety"
        description="Stop all trading immediately or resume when you are ready. Every action is recorded below."
      />

      <SessionNotice />

      <MarketKillSwitchesCard
        cryptoStatus={cryptoStatus}
        hasSession={hasSession}
        onChanged={() => {
          reloadCryptoStatus();
          reloadOverview();
          systemApi.reload();
        }}
      />

      {!run ? (
        <Card>
          <Stack gap="md">
            <Group gap="sm">
              <ThemeIcon size={44} radius="xl" color="teal" variant="light">
                <IconShieldCheck size={24} />
              </ThemeIcon>
              <Stack gap={2}>
                <Title order={3}>No active trading run yet</Title>
                <Text size="sm" c="dimmed">
                  Once you start a {runWords(mode).lower} or connect the desk,
                  the emergency stop button controls it directly here.
                </Text>
              </Stack>
            </Group>
          </Stack>
        </Card>
      ) : (
        <Loaded state={systemApi.state}>
          {(view) => {
            if (!view) return null;
            const engaged = view.kill_switch.engaged;
            const safetyEvents = view.events.filter((e) =>
              e.kind.includes("kill_switch"),
            );

            return (
              <>
                <Card
                  style={{
                    borderColor: engaged
                      ? "var(--mantine-color-red-6)"
                      : undefined,
                    borderWidth: engaged ? 2 : 1,
                  }}
                >
                  <Stack gap="lg">
                    <Group
                      justify="space-between"
                      align="center"
                      wrap="wrap"
                      gap="md"
                    >
                      <Group gap="sm">
                        <ThemeIcon
                          size={48}
                          radius="xl"
                          color={engaged ? "red" : "teal"}
                          variant="light"
                        >
                          {engaged ? (
                            <IconAlertOctagon size={26} />
                          ) : (
                            <IconShieldCheck size={26} />
                          )}
                        </ThemeIcon>
                        <Stack gap={2}>
                          <Group gap="xs">
                            <Title order={3}>
                              {engaged
                                ? "Trading is stopped"
                                : "Trading is active"}
                            </Title>
                            <Badge
                              color={engaged ? "red" : "teal"}
                              variant="light"
                            >
                              {engaged ? "Stopped" : "Ready"}
                            </Badge>
                          </Group>
                          <Text size="sm" c="dimmed">
                            {engaged
                              ? (view.kill_switch.reason ??
                                "Paused by the emergency stop.")
                              : "The emergency stop is ready whenever you need it."}
                          </Text>
                        </Stack>
                      </Group>

                      <Group>
                        {!engaged && (
                          <Button
                            size="lg"
                            color="red"
                            leftSection={<IconAlertOctagon size={20} />}
                            onClick={() => {
                              setDialog("stop");
                            }}
                          >
                            Stop all trading
                          </Button>
                        )}
                        {engaged && (
                          <Button
                            size="lg"
                            color="teal"
                            variant="light"
                            disabled={!hasSession}
                            leftSection={<IconPlayerPlay size={20} />}
                            onClick={() => {
                              setDialog("resume");
                            }}
                          >
                            Resume trading
                          </Button>
                        )}
                      </Group>
                    </Group>

                    <Alert color={engaged ? "red" : "gray"} variant="light">
                      <Text size="sm">
                        <strong>What &ldquo;stopped&rdquo; means:</strong> No
                        new trades. Open trades keep their stop-loss so they
                        stay protected.
                      </Text>
                    </Alert>
                  </Stack>
                </Card>

                {/* Safety log */}
                <Card>
                  <Stack gap="sm">
                    <Group gap="xs">
                      <IconHistory size={18} />
                      <Title order={4}>Safety log</Title>
                    </Group>
                    {safetyEvents.length === 0 ? (
                      <Empty>Trading has never been stopped in this run.</Empty>
                    ) : (
                      <Stack gap="xs">
                        {safetyEvents.map((e, idx) => (
                          <Stack key={e.seq} gap={4}>
                            {idx > 0 && <Divider />}
                            <Group justify="space-between" wrap="wrap" gap="xs">
                              <Group gap="xs">
                                <Badge
                                  size="xs"
                                  variant="light"
                                  color={
                                    e.kind.includes("engaged") ? "red" : "teal"
                                  }
                                >
                                  {e.kind.includes("engaged")
                                    ? "Stopped"
                                    : "Resumed"}
                                </Badge>
                                <Text size="sm">{e.detail}</Text>
                              </Group>
                              <Text size="xs" c="dimmed">
                                <RelativeTime past iso={e.time} />
                              </Text>
                            </Group>
                          </Stack>
                        ))}
                      </Stack>
                    )}
                  </Stack>
                </Card>
              </>
            );
          }}
        </Loaded>
      )}

      <AlertsCard hasSession={hasSession} />

      {/* Locked safety guarantees */}
      <Card>
        <Stack gap="xs">
          <Group gap={6}>
            <IconLock size={16} />
            <Text size="sm" fw={600}>
              Always-on protections
            </Text>
          </Group>
          <Text size="xs" c="dimmed">
            • Every trade must have a stop-loss order.
          </Text>
          <Text size="xs" c="dimmed">
            • Whether the desk trades real money is set by hand, never from the
            dashboard.
          </Text>
          <Text size="xs" c="dimmed">
            • Daily, weekly, and total drawdown limits stop new trades
            automatically.
          </Text>
        </Stack>
      </Card>

      {/* Stop dialog */}
      <Modal
        opened={dialog === "stop"}
        onClose={close}
        title="Stop all trading?"
      >
        <Stack gap="md">
          <Text size="sm">
            No new trades will be placed. Any open trades keep their stop-loss.
            You can resume later from this page.
          </Text>
          <TextInput
            label="Reason (optional)"
            placeholder="Why are you stopping trading?"
            value={reason}
            maxLength={500}
            autoFocus
            onChange={(e) => {
              setReason(e.target.value);
            }}
          />
          {error && (
            <Alert color="red" variant="light" role="alert">
              {error}
            </Alert>
          )}
          <Group justify="flex-end">
            <Button variant="subtle" onClick={close} disabled={busy}>
              Cancel
            </Button>
            <Button
              color="red"
              loading={busy}
              onClick={() => {
                void engage();
              }}
            >
              Confirm stop
            </Button>
          </Group>
        </Stack>
      </Modal>

      {/* Resume dialog */}
      <Modal
        opened={dialog === "resume"}
        onClose={close}
        title="Resume trading?"
      >
        <Stack gap="md">
          <Text size="sm">
            The desk will be allowed to place new trades again. Make sure you
            know why it was stopped.
          </Text>
          <TextInput
            label={`Type ${CLEAR_WORD} to confirm`}
            placeholder={CLEAR_WORD}
            value={word}
            autoComplete="off"
            autoFocus
            onChange={(e) => {
              setWord(e.target.value);
            }}
          />
          <TextInput
            label="Reason"
            placeholder="Why is it safe to resume?"
            value={reason}
            maxLength={500}
            required
            onChange={(e) => {
              setReason(e.target.value);
            }}
          />
          {error && (
            <Alert color="red" variant="light" role="alert">
              {error}
            </Alert>
          )}
          <Group justify="flex-end">
            <Button variant="subtle" onClick={close} disabled={busy}>
              Cancel
            </Button>
            <Button
              color="teal"
              loading={busy}
              disabled={word !== CLEAR_WORD || reason.trim() === ""}
              onClick={() => {
                void resume();
              }}
            >
              Confirm resume
            </Button>
          </Group>
        </Stack>
      </Modal>
    </Stack>
  );
}
