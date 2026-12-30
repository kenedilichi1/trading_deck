import {
  Badge,
  Card,
  Group,
  SegmentedControl,
  Stack,
  Table,
  Text,
  Title,
} from "@mantine/core";
import { useState } from "react";
import { api } from "@/api/client";
import { Empty, Loaded } from "@/components/States";
import { useApi } from "@/hooks/useApi";
import type { CryptoJournalOutcome, CryptoJournalResponse } from "@/types/crypto";
import { utcLabel } from "@/utils/utcLabel";

type OutcomeFilter = "all" | CryptoJournalOutcome;
type SymbolFilter =
  | "all"
  | "BTCUSDT"
  | "ETHUSDT"
  | "SOLUSDT"
  | "BTCUSDT_SPOT"
  | "ETHUSDT_SPOT"
  | "SOLUSDT_SPOT";

const OUTCOME_OPTIONS: readonly { label: string; value: OutcomeFilter }[] = [
  { label: "All", value: "all" },
  { label: "filled", value: "filled" },
  { label: "dry_run", value: "dry_run" },
  { label: "rejected", value: "rejected" },
  { label: "emergency_closed", value: "emergency_closed" },
];

const SYMBOL_OPTIONS: readonly { label: string; value: SymbolFilter }[] = [
  { label: "All", value: "all" },
  { label: "BTCUSDT", value: "BTCUSDT" },
  { label: "ETHUSDT", value: "ETHUSDT" },
  { label: "SOLUSDT", value: "SOLUSDT" },
  { label: "BTCUSDT_SPOT", value: "BTCUSDT_SPOT" },
  { label: "ETHUSDT_SPOT", value: "ETHUSDT_SPOT" },
  { label: "SOLUSDT_SPOT", value: "SOLUSDT_SPOT" },
];

function isOutcomeFilter(value: string): value is OutcomeFilter {
  return (
    value === "all" ||
    value === "filled" ||
    value === "dry_run" ||
    value === "rejected" ||
    value === "emergency_closed"
  );
}

function isSymbolFilter(value: string): value is SymbolFilter {
  return (
    value === "all" ||
    value === "BTCUSDT" ||
    value === "ETHUSDT" ||
    value === "SOLUSDT" ||
    value === "BTCUSDT_SPOT" ||
    value === "ETHUSDT_SPOT" ||
    value === "SOLUSDT_SPOT"
  );
}

function outcomeColor(outcome: CryptoJournalOutcome): string {
  switch (outcome) {
    case "filled":
      return "teal";
    case "dry_run":
      return "indigo";
    case "rejected":
      return "gray";
    case "emergency_closed":
      return "red";
  }
}

export function CryptoJournalCard({
  refreshKey = 0,
}: {
  refreshKey?: number;
} = {}) {
  const [outcomeFilter, setOutcomeFilter] = useState<OutcomeFilter>("all");
  const [symbolFilter, setSymbolFilter] = useState<SymbolFilter>("all");

  const outcome = outcomeFilter === "all" ? undefined : outcomeFilter;
  const symbol = symbolFilter === "all" ? undefined : symbolFilter;
  const isFiltered = outcome !== undefined || symbol !== undefined;

  const journalApi = useApi<CryptoJournalResponse>(
    () => api.cryptoJournal({ outcome, symbol, limit: 50 }),
    `crypto-journal:${outcomeFilter}:${symbolFilter}:${refreshKey}`,
  );

  return (
    <Card data-testid="crypto-journal-card">
      <Stack gap="md">
        <Group justify="space-between" wrap="wrap" gap="sm">
          <Stack gap={2}>
            <Title order={4}>Decision journal</Title>
            <Text size="sm" c="dimmed">
              Every crypto order decision with bull/bear case, risk outcome, and
              kill-switch status.
            </Text>
          </Stack>
          <Group gap="sm" wrap="wrap">
            <SegmentedControl
              size="xs"
              aria-label="Journal outcome filter"
              value={outcomeFilter}
              onChange={(v) => {
                if (isOutcomeFilter(v)) setOutcomeFilter(v);
              }}
              data={OUTCOME_OPTIONS.map((opt) => ({
                label: opt.label,
                value: opt.value,
              }))}
            />
            <SegmentedControl
              size="xs"
              aria-label="Journal symbol filter"
              value={symbolFilter}
              onChange={(v) => {
                if (isSymbolFilter(v)) setSymbolFilter(v);
              }}
              data={SYMBOL_OPTIONS.map((opt) => ({
                label: opt.label,
                value: opt.value,
              }))}
            />
          </Group>
        </Group>

        <Loaded state={journalApi.state}>
          {(data) =>
            data.items.length === 0 ? (
              <Empty>
                {isFiltered
                  ? "No matching crypto decisions."
                  : "No crypto decisions recorded yet."}
              </Empty>
            ) : (
              <Stack gap="xs">
                {data.count > data.items.length && (
                  <Text size="xs" c="dimmed">
                    Showing latest {data.items.length} of {data.count} matching decisions.
                  </Text>
                )}
                <Table.ScrollContainer minWidth={820}>
                <Table striped highlightOnHover verticalSpacing="xs">
                  <Table.Thead>
                    <Table.Tr>
                      <Table.Th>Time (UTC)</Table.Th>
                      <Table.Th>Strategy</Table.Th>
                      <Table.Th>Symbol</Table.Th>
                      <Table.Th>Side</Table.Th>
                      <Table.Th ta="right">Qty</Table.Th>
                      <Table.Th ta="right">Entry / Stop</Table.Th>
                      <Table.Th>Outcome</Table.Th>
                      <Table.Th>Bull / Bear</Table.Th>
                      <Table.Th>Reasons</Table.Th>
                    </Table.Tr>
                  </Table.Thead>
                  <Table.Tbody>
                    {data.items.map((item, idx) => {
                      const isBuy = item.side.toLowerCase() === "buy";
                      return (
                        <Table.Tr
                          key={`${item.time}-${item.client_order_id}-${idx}`}
                        >
                          <Table.Td className="num">
                            {utcLabel(item.time)}
                          </Table.Td>
                          <Table.Td>{item.strategy}</Table.Td>
                          <Table.Td fw={600}>{item.symbol}</Table.Td>
                          <Table.Td>
                            <Badge
                              size="sm"
                              variant="light"
                              color={isBuy ? "teal" : "orange"}
                            >
                              {item.side.toUpperCase()}
                            </Badge>
                          </Table.Td>
                          <Table.Td ta="right" className="num">
                            {item.qty}
                          </Table.Td>
                          <Table.Td ta="right" className="num">
                            {item.entry_price} / {item.stop_loss}
                          </Table.Td>
                          <Table.Td>
                            <Badge
                              size="sm"
                              variant="light"
                              color={outcomeColor(item.outcome)}
                            >
                              {item.outcome}
                            </Badge>
                          </Table.Td>
                          <Table.Td>
                            {item.bull_case || item.bear_case ? (
                              <Stack gap={2}>
                                {item.bull_case && (
                                  <Text size="xs" c="teal">
                                    Bull: {item.bull_case}
                                  </Text>
                                )}
                                {item.bear_case && (
                                  <Text size="xs" c="orange">
                                    Bear: {item.bear_case}
                                  </Text>
                                )}
                              </Stack>
                            ) : (
                              <Text size="xs" c="dimmed">
                                —
                              </Text>
                            )}
                          </Table.Td>
                          <Table.Td>
                            <Group gap="xs" wrap="wrap">
                              {item.kill_switch_triggered && (
                                <Badge size="sm" variant="filled" color="red">
                                  KILL
                                </Badge>
                              )}
                              {item.reasons.length > 0 ? (
                                <Text size="sm">
                                  {item.reasons.join("; ")}
                                </Text>
                              ) : (
                                <Text size="sm" c="dimmed">
                                  —
                                </Text>
                              )}
                            </Group>
                          </Table.Td>
                        </Table.Tr>
                      );
                    })}
                  </Table.Tbody>
                </Table>
              </Table.ScrollContainer>
              </Stack>
            )
          }
        </Loaded>
      </Stack>
    </Card>
  );
}
