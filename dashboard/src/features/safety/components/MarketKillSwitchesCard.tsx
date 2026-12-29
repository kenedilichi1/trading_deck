import {
  Alert,
  Badge,
  Button,
  Card,
  Group,
  Modal,
  SimpleGrid,
  Stack,
  Text,
  TextInput,
  Title,
} from "@mantine/core";
import { notifications } from "@mantine/notifications";
import {
  IconAlertOctagon,
  IconCheck,
  IconPlayerPlay,
} from "@tabler/icons-react";
import { useState } from "react";
import { api } from "@/api/client";
import type { CryptoStatusResponse } from "@/types/crypto";

const CLEAR_WORD = "CLEAR";

type ResumeTarget = "forex" | "crypto" | "global" | null;

export function MarketKillSwitchesCard({
  cryptoStatus,
  hasSession,
  onChanged,
}: {
  cryptoStatus: CryptoStatusResponse | null;
  hasSession: boolean;
  onChanged: () => void;
}) {
  const [resumeTarget, setResumeTarget] = useState<ResumeTarget>(null);
  const [word, setWord] = useState("");
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState<"forex" | "crypto" | "global" | "resume" | null>(null);
  const [error, setError] = useState<string | null>(null);

  const forexEngaged = cryptoStatus?.forex_kill_switch?.engaged === true;
  const forexReason = cryptoStatus?.forex_kill_switch?.reason ?? null;
  const cryptoEngaged = cryptoStatus?.kill_switch.engaged === true;
  const cryptoReason = cryptoStatus?.kill_switch.reason ?? null;
  const globalEngaged = cryptoStatus?.global_kill_switch.engaged === true;
  const globalReason = cryptoStatus?.global_kill_switch.reason ?? null;

  const stopForex = async () => {
    setBusy("forex");
    setError(null);
    try {
      await api.engageForexKillSwitch();
      onChanged();
      notifications.show({
        color: "red",
        icon: <IconAlertOctagon size={16} />,
        title: "Forex trading stopped",
        message: "No new Forex trades will be placed. Crypto is unaffected.",
      });
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(null);
    }
  };

  const stopCrypto = async () => {
    setBusy("crypto");
    setError(null);
    try {
      await api.engageCryptoKillSwitch();
      onChanged();
      notifications.show({
        color: "orange",
        icon: <IconAlertOctagon size={16} />,
        title: "Crypto trading stopped",
        message: "No new crypto trades will be placed. Forex is unaffected.",
      });
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(null);
    }
  };

  const stopAll = async () => {
    setBusy("global");
    setError(null);
    try {
      await api.engageGlobalKillSwitch();
      onChanged();
      notifications.show({
        color: "red",
        icon: <IconAlertOctagon size={16} />,
        title: "All markets stopped",
        message: "Both Forex and Crypto trading are stopped.",
      });
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(null);
    }
  };

  const confirmResume = async () => {
    if (!resumeTarget || word !== CLEAR_WORD || reason.trim() === "") return;
    setBusy("resume");
    setError(null);
    try {
      if (resumeTarget === "forex") {
        await api.clearForexKillSwitch(word, reason.trim());
        notifications.show({
          color: "teal",
          icon: <IconCheck size={16} />,
          title: "Forex switch cleared",
          message: "Forex kill switch cleared and logged.",
        });
      } else if (resumeTarget === "crypto") {
        await api.clearCryptoKillSwitch(word, reason.trim());
        notifications.show({
          color: "teal",
          icon: <IconCheck size={16} />,
          title: "Crypto switch cleared",
          message: "Crypto kill switch cleared and logged.",
        });
      } else {
        await api.clearGlobalKillSwitch(word, reason.trim());
        notifications.show({
          color: "teal",
          icon: <IconCheck size={16} />,
          title: "Global switch cleared",
          message: "Global kill switch cleared and logged.",
        });
      }
      setResumeTarget(null);
      setWord("");
      setReason("");
      onChanged();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(null);
    }
  };

  const closeModal = () => {
    setResumeTarget(null);
    setWord("");
    setReason("");
    setError(null);
  };

  return (
    <>
      <Card data-testid="market-kill-switches">
        <Stack gap="md">
          <Stack gap={4}>
            <Title order={4}>Market Kill Switches</Title>
            <Text size="sm" c="dimmed">
              Stop Forex or Crypto independently, or halt both at once.{" "}
              <strong>
                Kill All overrides both Forex and Crypto even if an individual
                market switch is cleared.
              </strong>
            </Text>
          </Stack>

          {error && !resumeTarget && (
            <Alert color="red" variant="light" role="alert">
              {error}
            </Alert>
          )}

          <SimpleGrid cols={{ base: 1, md: 3 }} spacing="md">
            {/* Kill Forex */}
            <Card withBorder data-testid="kill-forex-card">
              <Stack gap="sm" justify="space-between" h="100%">
                <Stack gap={4}>
                  <Group justify="space-between" wrap="nowrap">
                    <Text fw={600} size="sm">
                      Kill Forex
                    </Text>
                    <Badge
                      size="sm"
                      variant="light"
                      color={forexEngaged || globalEngaged ? "red" : "teal"}
                    >
                      {forexEngaged || globalEngaged ? "Stopped" : "Ready"}
                    </Badge>
                  </Group>
                  <Text size="xs" c="dimmed">
                    {forexEngaged
                      ? (forexReason ?? "Forex trading stopped.")
                      : globalEngaged
                        ? "Stopped by Kill All."
                        : "Forex trading is ready. Crypto is unaffected."}
                  </Text>
                </Stack>
                {!forexEngaged ? (
                  <Button
                    size="sm"
                    color="red"
                    variant="light"
                    loading={busy === "forex"}
                    leftSection={<IconAlertOctagon size={16} />}
                    onClick={() => {
                      void stopForex();
                    }}
                  >
                    Stop Forex
                  </Button>
                ) : (
                  <Button
                    size="sm"
                    color="teal"
                    variant="light"
                    disabled={!hasSession}
                    leftSection={<IconPlayerPlay size={16} />}
                    onClick={() => {
                      setError(null);
                      setResumeTarget("forex");
                    }}
                  >
                    Resume Forex
                  </Button>
                )}
              </Stack>
            </Card>

            {/* Kill Crypto */}
            <Card
              withBorder
              data-testid="kill-crypto-card"
              style={{
                borderColor: cryptoEngaged
                  ? "var(--mantine-color-orange-6)"
                  : undefined,
              }}
            >
              <Stack gap="sm" justify="space-between" h="100%">
                <Stack gap={4}>
                  <Group justify="space-between" wrap="nowrap">
                    <Text fw={600} size="sm">
                      Kill Crypto
                    </Text>
                    <Badge
                      size="sm"
                      variant="light"
                      color={cryptoEngaged || globalEngaged ? "orange" : "teal"}
                    >
                      {cryptoEngaged || globalEngaged ? "Stopped" : "Ready"}
                    </Badge>
                  </Group>
                  <Text size="xs" c="dimmed">
                    {cryptoEngaged
                      ? (cryptoReason ?? "Crypto trading stopped.")
                      : globalEngaged
                        ? "Stopped by Kill All."
                        : "Crypto trading is ready. Forex is unaffected."}
                  </Text>
                </Stack>
                {!cryptoEngaged ? (
                  <Button
                    size="sm"
                    color="orange"
                    loading={busy === "crypto"}
                    leftSection={<IconAlertOctagon size={16} />}
                    onClick={() => {
                      void stopCrypto();
                    }}
                  >
                    Stop Crypto
                  </Button>
                ) : (
                  <Button
                    size="sm"
                    color="teal"
                    variant="light"
                    disabled={!hasSession}
                    leftSection={<IconPlayerPlay size={16} />}
                    onClick={() => {
                      setError(null);
                      setResumeTarget("crypto");
                    }}
                  >
                    Resume Crypto
                  </Button>
                )}
              </Stack>
            </Card>

            {/* Kill All */}
            <Card
              withBorder
              data-testid="kill-all-card"
              style={{
                borderColor: globalEngaged
                  ? "var(--mantine-color-red-6)"
                  : undefined,
              }}
            >
              <Stack gap="sm" justify="space-between" h="100%">
                <Stack gap={4}>
                  <Group justify="space-between" wrap="nowrap">
                    <Text fw={600} size="sm">
                      Kill All
                    </Text>
                    <Badge
                      size="sm"
                      variant="light"
                      color={globalEngaged ? "red" : "teal"}
                    >
                      {globalEngaged ? "Stopped" : "Ready"}
                    </Badge>
                  </Group>
                  <Text size="xs" c="dimmed">
                    {globalEngaged
                      ? (globalReason ?? "All markets stopped.")
                      : "Halts both Forex and Crypto immediately."}
                  </Text>
                </Stack>
                {!globalEngaged ? (
                  <Button
                    size="sm"
                    color="red"
                    loading={busy === "global"}
                    leftSection={<IconAlertOctagon size={16} />}
                    onClick={() => {
                      void stopAll();
                    }}
                  >
                    Stop All Markets
                  </Button>
                ) : (
                  <Button
                    size="sm"
                    color="teal"
                    variant="light"
                    disabled={!hasSession}
                    leftSection={<IconPlayerPlay size={16} />}
                    onClick={() => {
                      setError(null);
                      setResumeTarget("global");
                    }}
                  >
                    Resume All
                  </Button>
                )}
              </Stack>
            </Card>
          </SimpleGrid>
        </Stack>
      </Card>

      <Modal
        opened={resumeTarget !== null}
        onClose={closeModal}
        title={
          resumeTarget === "forex"
            ? "Resume Forex trading?"
            : resumeTarget === "crypto"
              ? "Resume Crypto trading?"
              : "Resume All Markets?"
        }
      >
        <Stack gap="md">
          <Text size="sm">
            {resumeTarget === "forex"
              ? "This clears the Forex kill switch. If Kill All is active, Forex stays stopped until Kill All is also cleared."
              : resumeTarget === "crypto"
                ? "This clears the crypto kill switch. If Kill All is active, crypto stays stopped until Kill All is also cleared."
                : "This clears the global kill switch so both Forex and Crypto may resume unless individually stopped."}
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
            <Button variant="subtle" onClick={closeModal} disabled={busy !== null}>
              Cancel
            </Button>
            <Button
              color="teal"
              loading={busy === "resume"}
              disabled={word !== CLEAR_WORD || reason.trim() === ""}
              onClick={() => {
                void confirmResume();
              }}
            >
              Confirm resume
            </Button>
          </Group>
        </Stack>
      </Modal>
    </>
  );
}
