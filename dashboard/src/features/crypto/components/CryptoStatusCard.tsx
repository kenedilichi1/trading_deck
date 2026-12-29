import { Badge, Card, Group, Stack, Table, Text, Title } from "@mantine/core";
import { CryptoModeBadge } from "@/components/Shell";
import type { CryptoStatusResponse } from "@/types/crypto";

function formatPct(value: number | null, decimals = 4): string {
  if (value === null || !Number.isFinite(value)) return "—";
  const sign = value > 0 ? "+" : "";
  return `${sign}${value.toFixed(decimals)}%`;
}

export function CryptoStatusCard({ status }: { status: CryptoStatusResponse }) {
  return (
    <Card data-testid="crypto-instruments">
      <Stack gap="md">
        <Group justify="space-between" wrap="wrap" gap="sm">
          <Group gap="sm" wrap="wrap">
            <Title order={4}>Crypto status &amp; instruments</Title>
            <CryptoModeBadge mode={status.mode} />
          </Group>
          <Group gap="xs" wrap="wrap">
            <Badge
              color={status.kill_switch.engaged ? "red" : "teal"}
              variant="light"
              data-testid="crypto-status-kill"
            >
              Crypto switch: {status.kill_switch.engaged ? "Stopped" : "Ready"}
            </Badge>
            <Badge
              color={status.global_kill_switch.engaged ? "red" : "teal"}
              variant="light"
              data-testid="crypto-status-global-kill"
            >
              Global switch:{" "}
              {status.global_kill_switch.engaged ? "Stopped" : "Ready"}
            </Badge>
          </Group>
        </Group>

        <Table.ScrollContainer minWidth={560}>
          <Table striped highlightOnHover verticalSpacing="xs">
            <Table.Thead>
              <Table.Tr>
                <Table.Th>Symbol</Table.Th>
                <Table.Th>Market</Table.Th>
                <Table.Th>Min / Step qty</Table.Th>
                <Table.Th>Funding</Table.Th>
                <Table.Th ta="right">Latest 8h</Table.Th>
                <Table.Th ta="right">Annualized</Table.Th>
                <Table.Th ta="right">Records</Table.Th>
              </Table.Tr>
            </Table.Thead>
            <Table.Tbody>
              {status.instruments.map((inst) => (
                <Table.Tr key={inst.symbol}>
                  <Table.Td fw={600}>{inst.symbol}</Table.Td>
                  <Table.Td>
                    <Badge
                      size="sm"
                      variant="light"
                      color={
                        inst.market_kind === "crypto_perp" ? "indigo" : "gray"
                      }
                    >
                      {inst.market_kind === "crypto_perp" ? "Perp" : "Spot"}
                    </Badge>
                  </Table.Td>
                  <Table.Td className="num">
                    <Text size="sm" className="num">
                      {inst.min_qty} / {inst.qty_step}
                    </Text>
                  </Table.Td>
                  <Table.Td>
                    {inst.funding_interval_hours !== null
                      ? `${inst.funding_interval_hours}h`
                      : "—"}
                  </Table.Td>
                  <Table.Td ta="right" className="num">
                    {formatPct(inst.latest_funding_rate_pct, 4)}
                  </Table.Td>
                  <Table.Td ta="right" className="num">
                    {formatPct(inst.latest_annualized_pct, 2)}
                  </Table.Td>
                  <Table.Td ta="right" className="num">
                    {inst.funding_count}
                  </Table.Td>
                </Table.Tr>
              ))}
            </Table.Tbody>
          </Table>
        </Table.ScrollContainer>
      </Stack>
    </Card>
  );
}
