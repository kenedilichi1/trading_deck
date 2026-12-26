import { FreshnessChip } from "@/components/ui/Chips";
import { describeFetchAge } from "@/lib/freshness";
import { useNow } from "@/lib/useNow";
import {
  Badge,
  Card,
  Group,
  Skeleton,
  Stack,
  Table,
  Text,
  Title,
} from "@mantine/core";
import type { PositionView } from "../../api/types";
import { Money, Pips, Price } from "../../components/ui/Numbers";
import { pipsBetween } from "../../lib/numbers";
import { pairLabel } from "../../lib/plainEnglish";

/** Money lost if the stop is hit. Only known for pairs quoted in dollars (EUR/USD, GBP/USD...). */
function riskAtStop(p: PositionView): number | null {
  if (!p.symbol.endsWith("USD")) return null;
  return p.units * Math.abs(Number(p.entry_price) - Number(p.stop_price));
}

export function OpenPositions({
  positions,
  updatedAt,
}: {
  positions: PositionView[] | null;
  updatedAt: string | null;
}) {
  const now = useNow(5_000);
  return (
    <Card data-testid="open-positions">
      <Stack gap="sm">
        <Group justify="space-between">
          <Title order={3}>Open trades</Title>
          {updatedAt && (
            <FreshnessChip
              freshness={describeFetchAge(
                updatedAt,
                now,
                20_000,
                "Open trades",
              )}
            />
          )}
        </Group>
        {positions === null ? (
          <Skeleton height={60} data-testid="positions-loading" />
        ) : positions.length === 0 ? (
          <Text size="sm" c="dimmed">
            No trades are open. When the desk opens one, its stop-loss shows
            here.
          </Text>
        ) : (
          <Table.ScrollContainer minWidth={520}>
            <Table verticalSpacing="xs" highlightOnHover>
              <Table.Thead>
                <Table.Tr>
                  <Table.Th>Pair</Table.Th>
                  <Table.Th>Entry</Table.Th>
                  <Table.Th>Stop-loss</Table.Th>
                  <Table.Th>Stop is</Table.Th>
                  <Table.Th ta="right">Loss if stopped</Table.Th>
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {positions.map((p) => {
                  const risk = riskAtStop(p);
                  return (
                    <Table.Tr key={p.client_id}>
                      <Table.Td>
                        <Group gap="xs" wrap="nowrap">
                          <Text size="sm" fw={600}>
                            {pairLabel(p.symbol)}
                          </Text>
                          <Badge
                            size="sm"
                            variant="light"
                            color={p.side === "buy" ? "teal" : "red"}
                          >
                            {p.side === "buy" ? "Buy" : "Sell"}
                          </Badge>
                        </Group>
                      </Table.Td>
                      <Table.Td>
                        <Price
                          value={p.entry_price}
                          precision={5}
                          symbol={p.symbol}
                        />
                      </Table.Td>
                      <Table.Td>
                        <Price
                          value={p.stop_price}
                          precision={5}
                          symbol={p.symbol}
                        />
                      </Table.Td>
                      <Table.Td>
                        <Pips
                          unsigned
                          value={Math.abs(
                            pipsBetween(
                              Number(p.entry_price),
                              Number(p.stop_price),
                              p.symbol,
                            ),
                          )}
                        />{" "}
                        away
                      </Table.Td>
                      <Table.Td ta="right">
                        <Money value={risk} tone="none" />
                      </Table.Td>
                    </Table.Tr>
                  );
                })}
              </Table.Tbody>
            </Table>
          </Table.ScrollContainer>
        )}
      </Stack>
    </Card>
  );
}
