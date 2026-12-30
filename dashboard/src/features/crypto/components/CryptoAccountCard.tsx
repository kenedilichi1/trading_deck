import {
  Alert,
  Badge,
  Button,
  Card,
  Group,
  Modal,
  SimpleGrid,
  Stack,
  Table,
  Text,
  Title,
} from "@mantine/core";
import { notifications } from "@mantine/notifications";
import {
  IconAlertTriangle,
  IconCheck,
  IconRefresh,
} from "@tabler/icons-react";
import { useEffect, useRef, useState } from "react";
import { api } from "@/api/client";
import { Empty, Loaded } from "@/components/States";
import { Stat } from "@/components/ui/Layout";
import { useApi } from "@/hooks/useApi";
import type { CryptoAccountResponse } from "@/types/crypto";

type PendingPositionAction =
  | { kind: "close"; symbol: string }
  | { kind: "flatten" };

type ActionFeedback = {
  tone: "teal" | "red";
  message: string;
};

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
  hasSession = true,
  onPositionsChanged,
}: {
  refreshKey?: number;
  hasSession?: boolean;
  onPositionsChanged?: () => void;
}) {
  const accountApi = useApi<CryptoAccountResponse>(
    () => api.cryptoAccount(),
    `crypto-account:${refreshKey}`,
  );
  const mountedRef = useRef(true);
  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  const [pendingAction, setPendingAction] =
    useState<PendingPositionAction | null>(null);
  const [acting, setActing] = useState(false);
  const [feedback, setFeedback] = useState<ActionFeedback | null>(null);

  const accountData =
    accountApi.state.status === "ready" ? accountApi.state.data : null;
  const badge = accountData ? modeBadgeProps(accountData.account_mode) : null;
  const hasOpenPositions =
    accountData !== null &&
    accountData.connected &&
    accountData.account_mode === "testnet" &&
    (accountData.open_positions?.length ?? 0) > 0;

  const handleConfirmAction = async () => {
    if (!pendingAction) return;
    const action = pendingAction;
    setActing(true);
    setFeedback(null);
    try {
      if (action.kind === "close") {
        const res = await api.closeCryptoPosition(action.symbol);
        if (!mountedRef.current) return;
        if (res.ok) {
          const msg =
            res.detail || `Closed ${res.symbol} testnet position.`;
          setFeedback({ tone: "teal", message: msg });
          notifications.show({
            color: "teal",
            icon: <IconCheck size={16} />,
            title: "Position closed",
            message: msg,
          });
        } else {
          const msg =
            res.error ?? (res.detail || `Failed to close ${res.symbol}.`);
          setFeedback({ tone: "red", message: msg });
          notifications.show({
            color: "red",
            icon: <IconAlertTriangle size={16} />,
            title: "Close failed",
            message: msg,
          });
        }
      } else {
        const res = await api.flattenCryptoPositions();
        if (!mountedRef.current) return;
        if (res.ok) {
          const msg =
            res.closed_positions.length > 0
              ? `Flattened ${res.closed_positions.join(", ")} and cancelled open testnet orders.`
              : "Cancelled open testnet orders; no positions remained open.";
          setFeedback({ tone: "teal", message: msg });
          notifications.show({
            color: "teal",
            icon: <IconCheck size={16} />,
            title: "Testnet positions flattened",
            message: msg,
          });
        } else {
          const msg =
            res.errors.length > 0
              ? res.errors.join("; ")
              : "Failed to flatten testnet positions.";
          setFeedback({ tone: "red", message: msg });
          notifications.show({
            color: "red",
            icon: <IconAlertTriangle size={16} />,
            title: "Flatten failed",
            message: msg,
          });
        }
      }
      setPendingAction(null);
      accountApi.reload();
      onPositionsChanged?.();
    } catch (e) {
      if (!mountedRef.current) return;
      const msg = e instanceof Error ? e.message : String(e);
      setFeedback({ tone: "red", message: msg });
      notifications.show({
        color: "red",
        icon: <IconAlertTriangle size={16} />,
        title: action.kind === "close" ? "Close failed" : "Flatten failed",
        message: msg,
      });
      setPendingAction(null);
    } finally {
      if (mountedRef.current) setActing(false);
    }
  };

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
          <Group gap="xs" wrap="wrap">
            {hasOpenPositions && (
              <Button
                size="xs"
                variant="light"
                color="red"
                disabled={!hasSession || acting}
                onClick={() => {
                  setPendingAction({ kind: "flatten" });
                }}
              >
                Flatten all testnet
              </Button>
            )}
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
        </Group>

        {feedback && (
          <Alert
            color={feedback.tone}
            variant="light"
            role={feedback.tone === "red" ? "alert" : "status"}
            icon={
              feedback.tone === "teal" ? (
                <IconCheck size={16} />
              ) : (
                <IconAlertTriangle size={16} />
              )
            }
          >
            {feedback.message}
          </Alert>
        )}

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
                    <Table.ScrollContainer minWidth={720}>
                      <Table striped highlightOnHover verticalSpacing="xs">
                        <Table.Thead>
                          <Table.Tr>
                            <Table.Th>Symbol</Table.Th>
                            <Table.Th>Side</Table.Th>
                            <Table.Th ta="right">Qty</Table.Th>
                            <Table.Th ta="right">Entry</Table.Th>
                            <Table.Th ta="right">Stop-loss</Table.Th>
                            <Table.Th ta="right">Unrealised PnL</Table.Th>
                            <Table.Th ta="right">Action</Table.Th>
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
                                <Table.Td ta="right">
                                  <Button
                                    size="xs"
                                    variant="light"
                                    color="orange"
                                    disabled={!hasSession || acting}
                                    onClick={() => {
                                      setPendingAction({
                                        kind: "close",
                                        symbol: pos.symbol,
                                      });
                                    }}
                                  >
                                    Close
                                  </Button>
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

      <Modal
        opened={pendingAction !== null}
        onClose={() => {
          if (!acting) setPendingAction(null);
        }}
        title={
          pendingAction?.kind === "close"
            ? "Close testnet position"
            : "Flatten all testnet positions"
        }
        centered
      >
        <Stack gap="md">
          <Text size="sm">
            {pendingAction?.kind === "close"
              ? `Cancel open orders and market-close the ${pendingAction.symbol} testnet position?`
              : "Cancel all open Gate.io testnet orders/triggers and market-close every open position?"}
          </Text>
          <Group justify="flex-end" gap="sm">
            <Button
              variant="default"
              disabled={acting}
              onClick={() => {
                setPendingAction(null);
              }}
            >
              Cancel
            </Button>
            <Button
              color={pendingAction?.kind === "close" ? "orange" : "red"}
              loading={acting}
              onClick={() => {
                void handleConfirmAction();
              }}
            >
              {pendingAction?.kind === "close"
                ? "Confirm close"
                : "Confirm flatten"}
            </Button>
          </Group>
        </Stack>
      </Modal>
    </Card>
  );
}
