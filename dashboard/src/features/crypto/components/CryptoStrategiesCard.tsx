import { Badge, Card, Group, Stack, Table, Text, Title } from "@mantine/core";
import { Empty } from "@/components/States";
import type { CryptoStrategyView } from "@/types/crypto";

export function CryptoStrategiesCard({
  strategies,
}: {
  strategies: CryptoStrategyView[];
}) {
  return (
    <Card data-testid="crypto-strategies">
      <Stack gap="md">
        <Group justify="space-between" wrap="wrap" gap="xs">
          <Title order={4}>Crypto starter strategies</Title>
          <Text size="xs" c="dimmed">
            Validated against crypto instruments
          </Text>
        </Group>

        {strategies.length === 0 ? (
          <Empty>No crypto strategy specs found under strategies/crypto/.</Empty>
        ) : (
          <Table.ScrollContainer minWidth={520}>
            <Table striped highlightOnHover verticalSpacing="xs">
              <Table.Thead>
                <Table.Tr>
                  <Table.Th>Strategy</Table.Th>
                  <Table.Th>Pairs</Table.Th>
                  <Table.Th>Timeframe</Table.Th>
                  <Table.Th ta="right">Tunables</Table.Th>
                  <Table.Th>Status</Table.Th>
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {strategies.map((s) => (
                  <Table.Tr key={s.path}>
                    <Table.Td>
                      <Stack gap={2}>
                        <Text size="sm" fw={600}>
                          {s.name}
                        </Text>
                        {s.source && (
                          <Text size="xs" c="dimmed">
                            {s.source}
                          </Text>
                        )}
                        {!s.ok && s.errors.length > 0 && (
                          <Text size="xs" c="red">
                            {s.errors.join("; ")}
                          </Text>
                        )}
                      </Stack>
                    </Table.Td>
                    <Table.Td>
                      <Text size="sm">
                        {s.pairs.length > 0 ? s.pairs.join(", ") : "—"}
                      </Text>
                    </Table.Td>
                    <Table.Td>{s.timeframe ?? "—"}</Table.Td>
                    <Table.Td ta="right" className="num">
                      {s.tunable_count}
                    </Table.Td>
                    <Table.Td>
                      <Badge
                        size="sm"
                        variant="light"
                        color={s.ok ? "teal" : "red"}
                      >
                        {s.ok ? "Valid" : "Invalid"}
                      </Badge>
                    </Table.Td>
                  </Table.Tr>
                ))}
              </Table.Tbody>
            </Table>
          </Table.ScrollContainer>
        )}
      </Stack>
    </Card>
  );
}
