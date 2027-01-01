import { Alert, Modal, Stack, Table, Text } from "@mantine/core";
import { Loaded } from "@/components/States";
import { useShadowSignals } from "@/features/crypto/hooks/useCryptoShadow";
import { exitReasonLabel } from "@/features/crypto/utils/scorecard";
import { SHADOW_LEGEND, shadowNetLabel, shadowReasonColor } from "@/features/crypto/utils/shadow";
import type { CryptoShadowSignal, ScorecardDesk } from "@/types/crypto";
import { utcLabel } from "@/utils/utcLabel";

export interface ShadowFilter {
  title: string;
  desk: ScorecardDesk;
  strategy?: string;
  reason?: string;
}

function SignalRow({ s }: { s: CryptoShadowSignal }) {
  const waiting = s.status === "pending" || s.net_r === null;
  const color = waiting ? undefined : shadowReasonColor(s.reason, s.net_r);
  return (
    <Table.Tr data-testid={`shadow-signal-${s.signal_id}`}>
      <Table.Td>{utcLabel(s.bar_time)}</Table.Td>
      <Table.Td>{s.symbol}</Table.Td>
      <Table.Td>{s.side}</Table.Td>
      <Table.Td>
        {s.entry_price} / {s.stop_loss} / {s.take_profit ?? "—"}
      </Table.Td>
      <Table.Td>{s.exit_reason ? exitReasonLabel(s.exit_reason) : "—"}</Table.Td>
      <Table.Td>
        <Text size="sm" c={waiting ? "dimmed" : color} data-color={color}>
          {shadowNetLabel(s.status, s.net_r)}
        </Text>
      </Table.Td>
    </Table.Tr>
  );
}

export function ShadowDetail({ filter, onClose }: { filter: ShadowFilter; onClose: () => void }) {
  const signals = useShadowSignals(filter);
  return (
    <Modal opened onClose={onClose} size="xl" title={filter.title}>
      <Stack gap="md">
        <Loaded state={signals.state}>
          {(data) => (
            <Stack gap="sm">
              {(data.warnings ?? []).length > 0 && (
                <Alert color="yellow" variant="light" role="status">
                  {(data.warnings ?? []).map((w) => (
                    <Text key={w} size="xs">
                      {w}
                    </Text>
                  ))}
                </Alert>
              )}
              <Text size="xs" c="dimmed">
                {SHADOW_LEGEND}
              </Text>
              {data.signals.length === 0 ? (
                <Text size="sm" c="dimmed">
                  No signals to show here yet.
                </Text>
              ) : (
                <Table.ScrollContainer minWidth={640}>
                  <Table verticalSpacing={6}>
                    <Table.Thead>
                      <Table.Tr>
                        <Table.Th>Time (UTC)</Table.Th>
                        <Table.Th>Pair</Table.Th>
                        <Table.Th>Side</Table.Th>
                        <Table.Th>Entry / stop / target</Table.Th>
                        <Table.Th>Ended by</Table.Th>
                        <Table.Th>Net R</Table.Th>
                      </Table.Tr>
                    </Table.Thead>
                    <Table.Tbody>
                      {data.signals.map((s) => (
                        <SignalRow key={s.signal_id} s={s} />
                      ))}
                    </Table.Tbody>
                  </Table>
                </Table.ScrollContainer>
              )}
            </Stack>
          )}
        </Loaded>
      </Stack>
    </Modal>
  );
}
