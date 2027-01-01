import {
  Alert,
  Badge,
  Button,
  Card,
  Group,
  List,
  Modal,
  SimpleGrid,
  Stack,
  Switch,
  Table,
  Text,
  Title,
} from "@mantine/core";
import {
  IconAlertTriangle,
  IconPlayerPause,
  IconPlayerPlay,
} from "@tabler/icons-react";
import { useEffect, useState } from "react";
import { Stat } from "@/components/ui/Layout";
import { useCryptoAutopilot } from "@/features/crypto/hooks/useCryptoAutopilot";
import {
  autopilotStateView,
  countdownLabel,
  groupLanes,
} from "@/features/crypto/utils/autopilot";
import { utcLabel } from "@/utils/utcLabel";

export interface CryptoAutopilotCardProps {
  hasSession: boolean;
  effectiveKilled: boolean;
  /** Called when the autopilot finishes a cycle, so other cards can refresh. */
  onCycle: () => void;
  activeIntervalMs?: number;
  idleIntervalMs?: number;
}

function useNow(): Date {
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    const id = setInterval(() => {
      setNow(new Date());
    }, 1000);
    return () => {
      clearInterval(id);
    };
  }, []);
  return now;
}

export function CryptoAutopilotCard({
  hasSession,
  effectiveKilled,
  onCycle,
  activeIntervalMs,
  idleIntervalMs,
}: CryptoAutopilotCardProps) {
  const { status, error, busy, start, stop, clearActionError } =
    useCryptoAutopilot({ onCycle, activeIntervalMs, idleIntervalMs });
  const now = useNow();
  const [modalOpen, setModalOpen] = useState(false);
  const [testnet, setTestnet] = useState(true);
  const [spotPaper, setSpotPaper] = useState(true);

  const state = status?.state ?? "stopped";
  const view = autopilotStateView(state);
  const running = state === "running" || state === "starting";
  const groups = groupLanes(status?.lanes ?? []);
  const startBlocked = !hasSession || effectiveKilled || running || busy;

  const openModal = () => {
    setTestnet(true);
    setSpotPaper(true);
    clearActionError();
    setModalOpen(true);
  };

  const confirm = async () => {
    const ok = await start({
      enable_testnet: testnet,
      enable_spot_paper: spotPaper,
    });
    if (ok) setModalOpen(false);
  };

  return (
    <Card data-testid="crypto-autopilot-card">
      <Stack gap="md">
        <Group justify="space-between" wrap="wrap" gap="xs">
          <Stack gap={2}>
            <Group gap="xs">
              <Title order={4}>Autopilot</Title>
              <Badge
                data-testid="autopilot-state"
                color={view.color}
                variant="light"
              >
                {view.label}
              </Badge>
            </Group>
            <Text size="sm" c="dimmed">
              Runs every strategy lane at each bar close on Gate.io testnet and
              the $20 spot paper desk. Never live.
            </Text>
          </Stack>
          <Group gap="xs">
            {running ? (
              <Button
                variant="default"
                leftSection={<IconPlayerPause size={16} />}
                loading={busy}
                disabled={!hasSession}
                onClick={() => {
                  void stop();
                }}
              >
                Pause autopilot
              </Button>
            ) : (
              <Button
                leftSection={<IconPlayerPlay size={16} />}
                disabled={startBlocked}
                onClick={openModal}
              >
                Start crypto desk
              </Button>
            )}
          </Group>
        </Group>

        {effectiveKilled && (
          <Alert
            color="red"
            variant="light"
            role="alert"
            icon={<IconAlertTriangle size={16} />}
          >
            Start is disabled: a kill switch is engaged. Use Safety → Resume
            Crypto (or Resume Global) first.
          </Alert>
        )}

        {status?.halt_reason && (
          <Alert
            color="red"
            variant="light"
            role="alert"
            icon={<IconAlertTriangle size={16} />}
          >
            Halted: {status.halt_reason}
          </Alert>
        )}
        {status?.last_error && (
          <Alert color="orange" variant="light" role="status">
            Last error: {status.last_error}
          </Alert>
        )}
        {!modalOpen && error && (
          <Alert color="red" variant="light" role="alert">
            {error}
          </Alert>
        )}

        {status && (
          <SimpleGrid cols={{ base: 2, sm: 3, lg: 5 }} spacing="md">
            <Stat
              label="Next bar close"
              value={running ? countdownLabel(status.next_run_at, now) : "—"}
              hint={status.next_run_at ? utcLabel(status.next_run_at) : undefined}
            />
            <Stat
              label="Last cycle"
              value={status.last_cycle_at ? utcLabel(status.last_cycle_at) : "—"}
            />
            <div data-testid="autopilot-cycles">
              <Stat label="Cycles" value={String(status.cycles_completed)} />
            </div>
            <Stat label="Filled" value={String(status.trades_filled)} />
            <Stat label="Rejected" value={String(status.trades_rejected)} />
          </SimpleGrid>
        )}

        {groups.map((group) => (
          <Stack key={group.title} gap={4}>
            <Text size="sm" fw={600}>
              {group.title}
            </Text>
            <Table withRowBorders={false} verticalSpacing={4}>
              <Table.Thead>
                <Table.Tr>
                  <Table.Th>Symbol</Table.Th>
                  <Table.Th>Strategy</Table.Th>
                  <Table.Th>TF</Table.Th>
                  <Table.Th>Last bar</Table.Th>
                  <Table.Th>Outcome</Table.Th>
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {group.lanes.map((l) => (
                  <Table.Tr key={`${l.lane.spec}-${l.lane.symbol}`}>
                    <Table.Td>{l.lane.symbol}</Table.Td>
                    <Table.Td>{l.lane.spec}</Table.Td>
                    <Table.Td>{l.lane.timeframe}</Table.Td>
                    <Table.Td>
                      {l.last_bar_time ? utcLabel(l.last_bar_time) : "—"}
                    </Table.Td>
                    <Table.Td>{l.last_error ?? l.last_outcome ?? "—"}</Table.Td>
                  </Table.Tr>
                ))}
              </Table.Tbody>
            </Table>
          </Stack>
        ))}
      </Stack>

      <Modal
        opened={modalOpen}
        onClose={() => {
          setModalOpen(false);
        }}
        title="Start crypto desk"
      >
        <Stack gap="md">
          <Switch
            label="Run Gate.io Testnet (Futures)"
            checked={testnet}
            onChange={(e) => {
              setTestnet(e.currentTarget.checked);
            }}
          />
          <Switch
            label="Run Spot Paper ($20)"
            checked={spotPaper}
            onChange={(e) => {
              setSpotPaper(e.currentTarget.checked);
            }}
          />
          <List size="sm" spacing={2}>
            <List.Item>Testnet and paper only, never live.</List.Item>
            <List.Item>Every order has a stop-loss.</List.Item>
            <List.Item>Stop trading always wins over the autopilot.</List.Item>
          </List>
          {error && (
            <Alert color="red" variant="light" role="alert">
              {error}
            </Alert>
          )}
          <Group justify="flex-end">
            <Button
              variant="default"
              onClick={() => {
                setModalOpen(false);
              }}
            >
              Cancel
            </Button>
            <Button
              loading={busy}
              disabled={(!testnet && !spotPaper) || busy}
              onClick={() => {
                void confirm();
              }}
            >
              Confirm start
            </Button>
          </Group>
        </Stack>
      </Modal>
    </Card>
  );
}
