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
import { IconAlertTriangle, IconRefresh } from "@tabler/icons-react";
import { api } from "@/api/client";
import { Empty, Loaded } from "@/components/States";
import { Stat } from "@/components/ui/Layout";
import { useApi } from "@/hooks/useApi";
import type { CryptoAccountResponse } from "@/types/crypto";

function formatBalance(
  value: string | null | undefined,
  currency: string,
): string {
  if (value === null || value === undefined || value === "") return "—";
  return `${value} ${currency}`;
}

function pnlTone(value: string | null | undefined): string | undefined {
  if (value === null || value === undefined || value === "") return undefined;
  const num = Number(value);
  if (!Number.isFinite(num) || num === 0) return undefined;
  return num > 0 ? "teal" : "red";
}

function modeBadgeProps(accountMode: string): {
  label: string;
  color: string;
  variant: "light" | "filled";
} {
  const normalized = accountMode.toLowerCase();
  if (normalized === "live") {
    return { label: "LIVE", color: "red", variant: "filled" };
  }
  if (normalized === "testnet") {
    return { label: "TESTNET", color: "orange", variant: "light" };
  }
  if (normalized === "paper") {
    return { label: "PAPER", color: "teal", variant: "light" };
  }
  return {
    label: accountMode.toUpperCase(),
    color: "gray",
    variant: "light",
  };
}

export function CryptoAccountCard({
  refreshKey = 0,
}: {
  refreshKey?: number;
}) {
  const accountApi = useApi<CryptoAccountResponse>(
    () => api.cryptoAccount(),
    `crypto-account:${refreshKey}`,
  );

  const badge =
    accountApi.state.status === "ready"
      ? modeBadgeProps(accountApi.state.data.account_mode)
      : null;

  return (
    <Card data-testid="crypto-account-card">
      <Stack gap="md">
        <Group justify="space-between" wrap="wrap" gap="sm">
          <Group gap="sm" wrap="wrap">
            <Title order={4}>Gate.io testnet account &amp; positions</Title>
            {badge && (
              <Badge size="sm" variant={badge.variant} color={badge.color}>
                {badge.label}
              </Badge>
            )}
          </Group>
          <Button
            size="xs"
            variant="subtle"
            leftSection={<IconRefresh size={14} />}
            onClick={() => {
              accountApi.reload();
            }}
          >
            Refresh
          </Button>
        </Group>

        <Loaded state={accountApi.state}>
          {(data) => {
            if (!data.connected) {
              return (
                <Alert
                  color="yellow"
                  variant="light"
                  role="alert"
                  icon={<IconAlertTriangle size={16} />}
                  title="Gate.io testnet account not connected"
                >
                  <Stack gap={4}>
                    <Text size="sm">
                      {data.error ?? "Gate.io testnet account not connected."}
                    </Text>
                    <Text size="xs" c="dimmed">
                      Check your Gate.io testnet API credentials in .env or
                      click Refresh to retry.
                    </Text>
                  </Stack>
                </Alert>
              );
            }

            const positions = data.open_positions ?? [];
            const marginNum =
              data.position_margin !== null &&
              data.position_margin !== undefined
                ? Number(data.position_margin)
                : 0;
            const marginHint =
              Number.isFinite(marginNum) && marginNum > 0
                ? `Position margin: ${data.position_margin} ${data.currency}`
                : undefined;

            return (
              <Stack gap="md">
                {data.in_dual_mode && (
                  <Alert
                    color="yellow"
                    variant="light"
                    role="alert"
                    icon={<IconAlertTriangle size={16} />}
                    title="Dual / hedge position mode enabled"
                  >
                    This Gate.io account is in dual/hedge mode. Switch it to
                    single-position mode before running Testnet execution.
                  </Alert>
                )}

                <SimpleGrid cols={{ base: 2, sm: 4 }} spacing="md">
                  <Stat
                    label="Equity"
                    value={formatBalance(data.equity, data.currency)}
                  />
                  <Stat
                    label="Available"
                    value={formatBalance(data.available, data.currency)}
                  />
                  <Stat
                    label="Total balance"
                    value={formatBalance(data.total, data.currency)}
                  />
                  <Stat
                    label="Unrealised PnL"
                    value={
                      <Text span inherit c={pnlTone(data.unrealised_pnl)}>
                        {formatBalance(data.unrealised_pnl, data.currency)}
                      </Text>
                    }
                    hint={marginHint}
                  />
                </SimpleGrid>

                <Stack gap="xs">
                  <Text size="sm" fw={600}>
                    Open positions
                  </Text>
                  {positions.length === 0 ? (
                    <Empty>No open Gate.io testnet positions.</Empty>
                  ) : (
                    <Table.ScrollContainer minWidth={640}>
                      <Table striped highlightOnHover verticalSpacing="xs">
                        <Table.Thead>
                          <Table.Tr>
                            <Table.Th>Symbol</Table.Th>
                            <Table.Th>Side</Table.Th>
                            <Table.Th ta="right">Qty</Table.Th>
                            <Table.Th ta="right">Entry</Table.Th>
                            <Table.Th ta="right">Stop-loss</Table.Th>
                            <Table.Th ta="right">Unrealised PnL</Table.Th>
                          </Table.Tr>
                        </Table.Thead>
                        <Table.Tbody>
                          {positions.map((pos) => {
                            const isBuy = pos.side === "buy";
                            const stopVerified =
                              pos.stop_loss_verified && pos.stop_loss !== null;
                            return (
                              <Table.Tr key={`${pos.symbol}-${pos.side}`}>
                                <Table.Td fw={600}>{pos.symbol}</Table.Td>
                                <Table.Td>
                                  <Badge
                                    size="sm"
                                    variant="light"
                                    color={isBuy ? "teal" : "orange"}
                                  >
                                    {pos.side.toUpperCase()}
                                  </Badge>
                                </Table.Td>
                                <Table.Td ta="right" className="num">
                                  {pos.qty}
                                </Table.Td>
                                <Table.Td ta="right" className="num">
                                  {pos.avg_price}
                                </Table.Td>
                                <Table.Td ta="right">
                                  <Group
                                    gap="xs"
                                    justify="flex-end"
                                    wrap="nowrap"
                                  >
                                    <Text size="sm" className="num">
                                      {pos.stop_loss ?? "—"}
                                    </Text>
                                    <Badge
                                      size="sm"
                                      variant="light"
                                      color={stopVerified ? "teal" : "red"}
                                    >
                                      {stopVerified
                                        ? "Verified"
                                        : pos.stop_loss === null
                                          ? "Missing"
                                          : "Invalid"}
                                    </Badge>
                                  </Group>
                                </Table.Td>
                                <Table.Td ta="right" className="num">
                                  <Text
                                    size="sm"
                                    fw={600}
                                    c={pnlTone(pos.unrealised_pnl)}
                                  >
                                    {pos.unrealised_pnl}
                                  </Text>
                                </Table.Td>
                              </Table.Tr>
                            );
                          })}
                        </Table.Tbody>
                      </Table>
                    </Table.ScrollContainer>
                  )}
                </Stack>
              </Stack>
            );
          }}
        </Loaded>
      </Stack>
    </Card>
  );
}
