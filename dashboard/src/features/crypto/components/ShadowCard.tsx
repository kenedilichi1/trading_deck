import { Alert, Card, SegmentedControl, Stack, Table, Text, Title } from "@mantine/core";
import { useState } from "react";
import { Loaded } from "@/components/States";
import { ShadowDetail, type ShadowFilter } from "@/features/crypto/components/ShadowDetail";
import { SHADOW_POLL_MS, useCryptoShadowSummary } from "@/features/crypto/hooks/useCryptoShadow";
import { deskTitle } from "@/features/crypto/utils/autopilot";
import { fmtR, pctLabel } from "@/features/crypto/utils/scorecard";
import {
  isSafetyStop,
  SHADOW_EMPTY_TEXT,
  SHADOW_LEGEND,
  shadowRColor,
  shadowReasonColor,
} from "@/features/crypto/utils/shadow";
import type {
  CryptoShadowReasonRow,
  CryptoShadowStrategyRow,
  ScorecardDesk,
} from "@/types/crypto";

function activate(open: () => void) {
  return {
    style: { cursor: "pointer" },
    tabIndex: 0,
    onClick: open,
    onKeyDown: (e: { key: string }) => {
      if (e.key === "Enter") open();
    },
  };
}

function ReasonTable({
  rows,
  onOpen,
}: {
  rows: CryptoShadowReasonRow[];
  onOpen: (row: CryptoShadowReasonRow) => void;
}) {
  return (
    <Table.ScrollContainer minWidth={720}>
      <Table highlightOnHover verticalSpacing={6}>
        <Table.Thead>
          <Table.Tr>
            <Table.Th>What the rules did</Table.Th>
            <Table.Th>Blocked</Table.Th>
            <Table.Th>Resolved</Table.Th>
            <Table.Th>Average net R</Table.Th>
            <Table.Th>Would have won / lost</Table.Th>
          </Table.Tr>
        </Table.Thead>
        <Table.Tbody>
          {rows.map((r) => {
            const color = shadowReasonColor(r.reason, r.avg_net_r);
            return (
              <Table.Tr
                key={r.reason}
                data-testid={`shadow-reason-${r.reason}`}
                {...activate(() => {
                  onOpen(r);
                })}
              >
                <Table.Td>
                  <Text size="sm" fw={600}>
                    {r.text}
                  </Text>
                </Table.Td>
                <Table.Td>{r.blocked}</Table.Td>
                <Table.Td>{r.resolved}</Table.Td>
                <Table.Td>
                  {color ? (
                    <Text size="sm" c={color} data-color={color}>
                      {fmtR(r.avg_net_r)}
                    </Text>
                  ) : (
                    <Text size="sm">{fmtR(r.avg_net_r)}</Text>
                  )}
                </Table.Td>
                <Table.Td>
                  {isSafetyStop(r.reason)
                    ? "Safety stop"
                    : `${String(r.blocked_winners ?? 0)} winners / ${String(r.blocked_losers ?? 0)} losers`}
                </Table.Td>
              </Table.Tr>
            );
          })}
        </Table.Tbody>
      </Table>
    </Table.ScrollContainer>
  );
}

function StrategyTable({
  rows,
  showDesk,
  onOpen,
}: {
  rows: CryptoShadowStrategyRow[];
  showDesk: boolean;
  onOpen: (row: CryptoShadowStrategyRow) => void;
}) {
  return (
    <Table.ScrollContainer minWidth={640}>
      <Table highlightOnHover verticalSpacing={6}>
        <Table.Thead>
          <Table.Tr>
            <Table.Th>Strategy</Table.Th>
            <Table.Th>Signals</Table.Th>
            <Table.Th>Resolved</Table.Th>
            <Table.Th>Pending</Table.Th>
            <Table.Th>Safety stops</Table.Th>
            <Table.Th>Expectancy (net R)</Table.Th>
            <Table.Th>Win rate</Table.Th>
          </Table.Tr>
        </Table.Thead>
        <Table.Tbody>
          {rows.map((r) => {
            const color = shadowRColor(r.expectancy_net_r);
            return (
              <Table.Tr
                key={`${r.desk}-${r.strategy}`}
                data-testid={`shadow-strategy-${r.desk}-${r.strategy}`}
                {...activate(() => {
                  onOpen(r);
                })}
              >
                <Table.Td>
                  <Text size="sm" fw={600}>
                    {r.strategy.replace(/_/g, " ")}
                  </Text>
                  {showDesk && (
                    <Text size="xs" c="dimmed">
                      {deskTitle(r.desk)}
                    </Text>
                  )}
                </Table.Td>
                <Table.Td>{r.signals}</Table.Td>
                <Table.Td>{r.resolved}</Table.Td>
                <Table.Td>{r.pending}</Table.Td>
                <Table.Td>{r.safety_stop_signals}</Table.Td>
                <Table.Td>
                  <Text size="sm" c={color} data-color={color}>
                    {fmtR(r.expectancy_net_r)}
                  </Text>
                </Table.Td>
                <Table.Td>{pctLabel(r.win_rate)}</Table.Td>
              </Table.Tr>
            );
          })}
        </Table.Tbody>
      </Table>
    </Table.ScrollContainer>
  );
}

export function ShadowCard({
  refreshKey = 0,
  pollMs = SHADOW_POLL_MS,
}: {
  refreshKey?: number;
  pollMs?: number;
}) {
  const [desk, setDesk] = useState<ScorecardDesk>("all");
  const [open, setOpen] = useState<ShadowFilter | null>(null);
  const { state } = useCryptoShadowSummary(desk, refreshKey, pollMs);

  return (
    <Card data-testid="shadow-card">
      <Stack gap="md">
        <Stack gap={2}>
          <Title order={4}>Blocked trades (shadow)</Title>
          <Text size="sm" c="dimmed">
            Are the rules that blocked trades saving you money or costing you good trades?
          </Text>
        </Stack>
        <SegmentedControl
          value={desk}
          onChange={(v) => {
            setDesk(v);
          }}
          data={[
            { value: "testnet", label: "Testnet" },
            { value: "spot_paper", label: "Spot Paper" },
            { value: "all", label: "All" },
          ]}
        />
        <Loaded state={state}>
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
              {data.reasons.length === 0 && data.strategies.length === 0 ? (
                <Text size="sm" c="dimmed">
                  {SHADOW_EMPTY_TEXT}
                </Text>
              ) : (
                <>
                  <Text size="xs" c="dimmed">
                    {SHADOW_LEGEND}
                  </Text>
                  <ReasonTable
                    rows={data.reasons}
                    onOpen={(r) => {
                      setOpen({ title: r.label, desk, reason: r.reason });
                    }}
                  />
                  <StrategyTable
                    rows={data.strategies}
                    showDesk={desk === "all"}
                    onOpen={(r) => {
                      setOpen({
                        title: `${r.strategy.replace(/_/g, " ")} · ${deskTitle(r.desk)}`,
                        desk: r.desk,
                        strategy: r.strategy,
                      });
                    }}
                  />
                </>
              )}
            </Stack>
          )}
        </Loaded>
      </Stack>
      {open && (
        <ShadowDetail
          filter={open}
          onClose={() => {
            setOpen(null);
          }}
        />
      )}
    </Card>
  );
}
