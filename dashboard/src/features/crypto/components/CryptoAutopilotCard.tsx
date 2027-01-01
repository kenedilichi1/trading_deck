import {
  Alert,
  Badge,
  Button,
  Card,
  Group,
  SimpleGrid,
  Stack,
  Table,
  Text,
  Title,
} from "@mantine/core";
import {
  IconAlertTriangle,
  IconPlayerPlay,
  IconPlayerStop,
  IconWifiOff,
} from "@tabler/icons-react";
import { useEffect, useState } from "react";
import { Stat } from "@/components/ui/Layout";
import { AutopilotStartDialog } from "@/features/crypto/components/AutopilotStartDialog";
import { type DeskAction, useCryptoAutopilot } from "@/features/crypto/hooks/useCryptoAutopilot";
import {
  autopilotStateView,
  countdownLabel,
  deskTitle,
  laneStrategyName,
} from "@/features/crypto/utils/autopilot";
import { laneReasonLabel } from "@/features/crypto/utils/scorecard";
import { api } from "@/api/client";
import type {
  AutopilotDesk,
  CryptoAutopilotCatalogue,
  CryptoAutopilotStatus,
} from "@/types/crypto";
import { utcLabel } from "@/utils/utcLabel";

export interface CryptoAutopilotCardProps {
  hasSession: boolean;
  effectiveKilled: boolean;
  /** Called when a desk finishes a cycle, so other cards can refresh. */
  onCycle: () => void;
  activeIntervalMs?: number;
  idleIntervalMs?: number;
}

function networkNote(failures: number, since: string | null | undefined): string {
  const when = since ? ` since ${utcLabel(since).split(" ").slice(2).join(" ")}` : "";
  const cycles = `${String(failures)} ${failures === 1 ? "cycle" : "cycles"}`;
  return `Network unavailable${when} (${cycles}). Still running — it retries at each bar; it halts if this lasts over 6 hours.`;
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

interface DeskPanelProps {
  desk: AutopilotDesk;
  status: CryptoAutopilotStatus;
  now: Date;
  hasSession: boolean;
  effectiveKilled: boolean;
  busy: DeskAction | null;
  catalogue: CryptoAutopilotCatalogue | null;
  onStart: () => void;
  onStop: () => void;
}

function DeskPanel({
  desk,
  status,
  now,
  hasSession,
  effectiveKilled,
  busy,
  catalogue,
  onStart,
  onStop,
}: DeskPanelProps) {
  const view = autopilotStateView(status.state);
  const running = status.state === "running" || status.state === "starting";
  const stopped = status.state === "stopped";
  return (
    <Stack gap="sm" data-testid={`autopilot-desk-${desk}`}>
      <Group justify="space-between" wrap="wrap" gap="xs">
        <Group gap="xs">
          <Title order={5}>{deskTitle(desk)}</Title>
          <Badge
            data-testid={`autopilot-state-${desk}`}
            color={view.color}
            variant="light"
          >
            {view.label}
          </Badge>
        </Group>
        <Group gap="xs">
          <Button
            size="xs"
            leftSection={<IconPlayerPlay size={16} />}
            disabled={!hasSession || effectiveKilled || running || busy !== null}
            onClick={onStart}
          >
            Start
          </Button>
          <Button
            size="xs"
            variant="default"
            leftSection={<IconPlayerStop size={16} />}
            loading={busy === "stop"}
            disabled={!hasSession || stopped}
            onClick={onStop}
          >
            Stop
          </Button>
        </Group>
      </Group>

      {status.halt_reason && (
        <Alert color="red" variant="light" role="alert" icon={<IconAlertTriangle size={16} />}>
          Halted: {status.halt_reason}
        </Alert>
      )}
      {status.network_failures > 0 && (
        <Alert
          color="orange"
          variant="light"
          role="status"
          data-testid={`autopilot-network-${desk}`}
          icon={<IconWifiOff size={16} />}
        >
          {networkNote(status.network_failures, status.degraded_since)}
        </Alert>
      )}
      {status.last_error && (
        <Alert color="orange" variant="light" role="status">
          Last error: {status.last_error}
        </Alert>
      )}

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
        <div data-testid={`autopilot-cycles-${desk}`}>
          <Stat label="Cycles" value={String(status.cycles_completed)} />
        </div>
        <Stat label="Filled" value={String(status.trades_filled)} />
        <Stat label="Rejected" value={String(status.trades_rejected)} />
      </SimpleGrid>

      {status.lanes.length > 0 && (
        <Table withRowBorders={false} verticalSpacing={4}>
          <Table.Thead>
            <Table.Tr>
              <Table.Th>Symbol</Table.Th>
              <Table.Th>Strategy</Table.Th>
              <Table.Th>TF</Table.Th>
              <Table.Th>Last bar</Table.Th>
              <Table.Th>Outcome</Table.Th>
              <Table.Th>Why</Table.Th>
            </Table.Tr>
          </Table.Thead>
          <Table.Tbody>
            {status.lanes.map((l) => (
              <Table.Tr key={`${l.lane.spec}-${l.lane.symbol}`}>
                <Table.Td>{l.lane.symbol}</Table.Td>
                <Table.Td>{laneStrategyName(l.lane.spec, desk, catalogue)}</Table.Td>
                <Table.Td>{l.lane.timeframe}</Table.Td>
                <Table.Td>{l.last_bar_time ? utcLabel(l.last_bar_time) : "—"}</Table.Td>
                <Table.Td>{l.last_error ?? l.last_outcome ?? "—"}</Table.Td>
                <Table.Td>{laneReasonLabel(l.last_reason)}</Table.Td>
              </Table.Tr>
            ))}
          </Table.Tbody>
        </Table>
      )}
    </Stack>
  );
}

export function CryptoAutopilotCard({
  hasSession,
  effectiveKilled,
  onCycle,
  activeIntervalMs,
  idleIntervalMs,
}: CryptoAutopilotCardProps) {
  const { desks, loadError, actionErrors, busy, start, stop, clearActionError } =
    useCryptoAutopilot({ onCycle, activeIntervalMs, idleIntervalMs });
  const [catalogue, setCatalogue] = useState<CryptoAutopilotCatalogue | null>(null);
  useEffect(() => {
    let current = true;
    api.getCryptoAutopilotCatalogue().then(
      (c) => {
        if (current) setCatalogue(c);
      },
      () => undefined,
    );
    return () => {
      current = false;
    };
  }, []);
  const now = useNow();
  const [dialogDesk, setDialogDesk] = useState<AutopilotDesk | null>(null);

  // The dialog owns its desk's action error; everything else shows here.
  const cardError =
    (dialogDesk === null ? loadError : null) ??
    (["testnet", "spot_paper"] as const)
      .filter((d) => d !== dialogDesk)
      .map((d) => actionErrors[d])
      .find((e) => e !== null) ??
    null;

  const confirm = async (desk: AutopilotDesk, strategies: string[]) => {
    if (await start(desk, strategies)) setDialogDesk(null);
  };

  return (
    <Card data-testid="crypto-autopilot-card">
      <Stack gap="md">
        <Stack gap={2}>
          <Title order={4}>Autopilot</Title>
          <Text size="sm" c="dimmed">
            Each desk runs its chosen strategies at every bar close, on its own
            Start and Stop. Gate.io testnet and Spot Paper only, never live.
          </Text>
        </Stack>

        {effectiveKilled && (
          <Alert color="red" variant="light" role="alert" icon={<IconAlertTriangle size={16} />}>
            Start is disabled: a kill switch is engaged. Use Safety → Resume Crypto
            (or Resume Global) first.
          </Alert>
        )}

        {cardError && (
          <Alert color="red" variant="light" role="alert">
            {cardError}
          </Alert>
        )}

        {desks &&
          (["testnet", "spot_paper"] as const).map((desk) => (
            <DeskPanel
              key={desk}
              desk={desk}
              status={desks[desk]}
              now={now}
              hasSession={hasSession}
              effectiveKilled={effectiveKilled}
              busy={busy[desk]}
              catalogue={catalogue}
              onStart={() => {
                clearActionError(desk);
                setDialogDesk(desk);
              }}
              onStop={() => {
                void stop(desk);
              }}
            />
          ))}
      </Stack>

      {dialogDesk && (
        <AutopilotStartDialog
          desk={dialogDesk}
          busy={busy[dialogDesk] === "start"}
          error={actionErrors[dialogDesk]}
          onConfirm={(strategies) => {
            void confirm(dialogDesk, strategies);
          }}
          onClose={() => {
            setDialogDesk(null);
          }}
        />
      )}
    </Card>
  );
}
