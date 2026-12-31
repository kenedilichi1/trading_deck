import {
  Alert,
  Badge,
  Button,
  Card,
  Group,
  NumberInput,
  SegmentedControl,
  SimpleGrid,
  Stack,
  Table,
  Tabs,
  Text,
  TextInput,
  Title,
} from "@mantine/core";
import { notifications } from "@mantine/notifications";
import {
  IconAlertTriangle,
  IconCheck,
  IconRefresh,
  IconRotateClockwise,
} from "@tabler/icons-react";
import { useEffect, useRef, useState } from "react";
import { api } from "@/api/client";
import { Empty, Loaded } from "@/components/States";
import { Stat } from "@/components/ui/Layout";
import { useApi } from "@/hooks/useApi";
import type {
  CryptoDepositCreateRequest,
  CryptoDepositsResponse,
  CryptoPaperResponse,
  CryptoSpotRulesResponse,
} from "@/types/crypto";
import { utcLabel } from "@/utils/utcLabel";

type CashflowKind = CryptoDepositCreateRequest["kind"];

function isCashflowKind(value: string): value is CashflowKind {
  return value === "deposit" || value === "withdrawal";
}

function parseFiniteNumber(value: number | string): number | null {
  if (typeof value === "number") return Number.isFinite(value) ? value : null;
  const trimmed = value.trim();
  if (trimmed === "") return null;
  const num = Number(trimmed);
  return Number.isFinite(num) ? num : null;
}

function formatUsdt(value: string | null | undefined): string {
  if (value === null || value === undefined || value === "") return "—";
  return `${value} USDT`;
}

function formatSignedUsdt(value: string | null | undefined): string {
  if (value === null || value === undefined || value === "") return "—";
  const num = Number(value);
  if (!Number.isFinite(num)) return `${value} USDT`;
  if (num > 0 && !value.startsWith("+")) return `+${value} USDT`;
  return `${value} USDT`;
}

function formatSignedR(value: string | number | null | undefined): string {
  if (value === null || value === undefined || value === "") return "—";
  const num = typeof value === "number" ? value : Number(value);
  if (!Number.isFinite(num)) return `${String(value)}R`;
  const sign = num > 0 ? "+" : "";
  return `${sign}${num.toFixed(2)}R`;
}

function formatFeePct(rateStr: string, multiplier = 1): string {
  const num = Number(rateStr);
  if (!Number.isFinite(num)) return "—";
  return `${(num * 100 * multiplier).toFixed(2)}%`;
}

function formatMinQuoteUsd(amountStr: string): string {
  const num = Number(amountStr);
  if (!Number.isFinite(num)) return `$${amountStr}`;
  return Number.isInteger(num) ? `$${num}` : `$${num.toFixed(2)}`;
}

function formatWinRateAvgR(
  winRatePct: number | null,
  avgR: number | null,
): string {
  if (winRatePct === null && avgR === null) return "—";
  const wr = winRatePct !== null ? `${winRatePct.toFixed(1)}%` : "—";
  const ar = avgR !== null ? formatSignedR(avgR) : "—";
  return `${wr} / ${ar}`;
}

export function CryptoMicroPaperCard({
  hasSession,
  refreshKey = 0,
}: {
  hasSession: boolean;
  refreshKey?: number;
}) {
  const paperApi = useApi<CryptoPaperResponse>(
    () => api.cryptoPaper(),
    `crypto-micro-paper:${refreshKey}`,
  );
  const rulesApi = useApi<CryptoSpotRulesResponse>(
    () => api.cryptoSpotRules(),
    "crypto-spot-rules",
  );
  const depositsApi = useApi<CryptoDepositsResponse>(
    () => api.cryptoDeposits(),
    "crypto-deposits",
  );

  const mountedRef = useRef(true);
  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  // Paper desk reset state
  const [startFloat, setStartFloat] = useState<number | string>(20);
  const [resetting, setResetting] = useState(false);
  const [resetError, setResetError] = useState<string | null>(null);

  // Deposits / withdrawals form state
  const [cashflowKind, setCashflowKind] = useState<CashflowKind>("deposit");
  const [amountUsdt, setAmountUsdt] = useState<number | string>("");
  const [ngnAmount, setNgnAmount] = useState<number | string>("");
  const [note, setNote] = useState("");
  const [savingCashflow, setSavingCashflow] = useState(false);
  const [cashflowError, setCashflowError] = useState<string | null>(null);

  const parsedStartFloat = parseFiniteNumber(startFloat);
  const parsedAmount = parseFiniteNumber(amountUsdt);
  const parsedNgn = parseFiniteNumber(ngnAmount);
  const effectiveRatePreview =
    parsedAmount !== null &&
    parsedAmount > 0 &&
    parsedNgn !== null &&
    parsedNgn > 0
      ? (parsedNgn / parsedAmount).toFixed(2)
      : null;

  const handleResetPaper = async () => {
    if (parsedStartFloat === null || parsedStartFloat < 5 || parsedStartFloat > 10000) {
      return;
    }
    setResetting(true);
    setResetError(null);
    try {
      await api.resetCryptoPaper({ start_equity_usdt: parsedStartFloat });
      if (!mountedRef.current) return;
      notifications.show({
        color: "teal",
        icon: <IconCheck size={16} />,
        title: "Paper desk reset",
        message: `Spot paper desk reset to ${parsedStartFloat} USDT.`,
      });
      paperApi.reload();
      depositsApi.reload();
    } catch (e) {
      if (!mountedRef.current) return;
      setResetError(e instanceof Error ? e.message : String(e));
    } finally {
      if (mountedRef.current) setResetting(false);
    }
  };

  const handleLogCashflow = async () => {
    if (parsedAmount === null || parsedAmount <= 0) return;
    setSavingCashflow(true);
    setCashflowError(null);
    try {
      await api.recordCryptoDeposit({
        kind: cashflowKind,
        amount_usdt: parsedAmount,
        ngn_amount: parsedNgn !== null && parsedNgn > 0 ? parsedNgn : null,
        note: note.trim(),
      });
      if (!mountedRef.current) return;
      notifications.show({
        color: "teal",
        icon: <IconCheck size={16} />,
        title:
          cashflowKind === "deposit"
            ? "Deposit logged"
            : "Withdrawal logged",
        message: `Recorded ${parsedAmount} USDT ${cashflowKind}.`,
      });
      setAmountUsdt("");
      setNgnAmount("");
      setNote("");
      paperApi.reload();
      depositsApi.reload();
    } catch (e) {
      if (!mountedRef.current) return;
      setCashflowError(e instanceof Error ? e.message : String(e));
    } finally {
      if (mountedRef.current) setSavingCashflow(false);
    }
  };

  return (
    <Card data-testid="crypto-micro-paper-card">
      <Stack gap="md">
        <Stack gap={2}>
          <Title order={4}>Spot paper desk, rules &amp; TWR</Title>
          <Text size="sm" c="dimmed">
            Local $20 spot paper simulator with micro risk limits, live Gate.io
            spot fee &amp; minimum order rules, and time-weighted return tracking.
          </Text>
        </Stack>

        <Tabs defaultValue="paper">
          <Tabs.List>
            <Tabs.Tab value="paper">Paper Desk ($20)</Tabs.Tab>
            <Tabs.Tab value="rules">Spot Rules &amp; Fees</Tabs.Tab>
            <Tabs.Tab value="deposits">Deposits vs Returns (TWR)</Tabs.Tab>
          </Tabs.List>

          <Tabs.Panel value="paper" pt="md">
            <Loaded state={paperApi.state}>
              {(paper) => {
                const limits = paper.effective_limits ?? null;
                const recentClosed = paper.closed_trades.slice(0, 10);

                return (
                  <Stack gap="md">
                    <Group justify="space-between" wrap="wrap" gap="sm">
                      <Group gap="xs" wrap="wrap">
                        {limits && (
                          <Badge
                            size="sm"
                            variant="light"
                            color={limits.is_micro_active ? "teal" : "gray"}
                          >
                            {limits.is_micro_active
                              ? "MICRO MODE"
                              : "NORMAL MODE"}
                          </Badge>
                        )}
                        {limits?.anti_martingale_halved && (
                          <Badge size="sm" variant="light" color="orange">
                            RISK HALVED (DD ≥ 10%)
                          </Badge>
                        )}
                      </Group>
                      <Button
                        size="xs"
                        variant="light"
                        leftSection={<IconRefresh size={14} />}
                        onClick={paperApi.reload}
                      >
                        Refresh
                      </Button>
                    </Group>

                    {paper.warning && (
                      <Alert
                        color="yellow"
                        variant="light"
                        role="status"
                        icon={<IconAlertTriangle size={16} />}
                      >
                        {paper.warning}
                      </Alert>
                    )}

                    <SimpleGrid cols={{ base: 2, sm: 3, lg: 6 }} spacing="md">
                      <Stat
                        label="Equity"
                        value={formatUsdt(paper.equity_usdt)}
                      />
                      <Stat
                        label="Available Cash"
                        value={formatUsdt(paper.cash_usdt)}
                      />
                      <Stat
                        label="Realised PnL"
                        value={formatSignedUsdt(paper.realised_pnl_usdt)}
                      />
                      <Stat
                        label="Unrealised PnL"
                        value={formatSignedUsdt(paper.unrealised_pnl_usdt)}
                      />
                      <Stat
                        label="Fees Paid"
                        value={formatUsdt(paper.total_fees_usdt)}
                      />
                      <Stat
                        label="Win Rate / Avg R"
                        value={formatWinRateAvgR(
                          paper.win_rate_pct,
                          paper.avg_r,
                        )}
                        hint={`${paper.trade_count} trades`}
                      />
                    </SimpleGrid>

                    {limits && (
                      <Text size="xs" c="dimmed" className="num">
                        {`Base risk ${limits.risk_pct}% · Max ${limits.max_risk_pct}% · Daily ${limits.daily_loss_pct}% · Weekly ${limits.weekly_loss_pct}% · Max DD ${limits.max_drawdown_pct}%`}
                      </Text>
                    )}

                    <Stack gap="xs">
                      <Text size="sm" fw={600}>
                        Open paper positions
                      </Text>
                      {paper.positions.length === 0 ? (
                        <Empty>No open spot paper positions.</Empty>
                      ) : (
                        <Table.ScrollContainer minWidth={720}>
                          <Table striped highlightOnHover verticalSpacing="xs">
                            <Table.Thead>
                              <Table.Tr>
                                <Table.Th>Symbol</Table.Th>
                                <Table.Th>Strategy</Table.Th>
                                <Table.Th ta="right">Qty</Table.Th>
                                <Table.Th ta="right">Entry</Table.Th>
                                <Table.Th ta="right">Stop</Table.Th>
                                <Table.Th ta="right">Target</Table.Th>
                                <Table.Th ta="right">MFE / MAE</Table.Th>
                                <Table.Th>Tag</Table.Th>
                              </Table.Tr>
                            </Table.Thead>
                            <Table.Tbody>
                              {paper.positions.map((pos) => (
                                <Table.Tr key={pos.position_id}>
                                  <Table.Td fw={600}>{pos.symbol}</Table.Td>
                                  <Table.Td>{pos.strategy}</Table.Td>
                                  <Table.Td ta="right" className="num">
                                    {pos.qty}
                                  </Table.Td>
                                  <Table.Td ta="right" className="num">
                                    {pos.entry_price}
                                  </Table.Td>
                                  <Table.Td ta="right" className="num">
                                    {pos.stop_loss}
                                  </Table.Td>
                                  <Table.Td ta="right" className="num">
                                    {pos.take_profit ?? "—"}
                                  </Table.Td>
                                  <Table.Td ta="right" className="num">
                                    {`${pos.mfe_price} / ${pos.mae_price}`}
                                  </Table.Td>
                                  <Table.Td>
                                    {pos.is_explore ? (
                                      <Badge
                                        size="xs"
                                        variant="light"
                                        color="violet"
                                      >
                                        EXPLORE
                                      </Badge>
                                    ) : (
                                      <Text size="xs" c="dimmed">
                                        —
                                      </Text>
                                    )}
                                  </Table.Td>
                                </Table.Tr>
                              ))}
                            </Table.Tbody>
                          </Table>
                        </Table.ScrollContainer>
                      )}
                    </Stack>

                    {recentClosed.length > 0 && (
                      <Stack gap="xs">
                        <Text size="sm" fw={600}>
                          Recent closed paper trades
                        </Text>
                        <Table.ScrollContainer minWidth={660}>
                          <Table striped highlightOnHover verticalSpacing="xs">
                            <Table.Thead>
                              <Table.Tr>
                                <Table.Th>Symbol</Table.Th>
                                <Table.Th>Strategy</Table.Th>
                                <Table.Th ta="right">Net PnL</Table.Th>
                                <Table.Th ta="right">R</Table.Th>
                                <Table.Th ta="right">MFE / MAE R</Table.Th>
                                <Table.Th>Exit reason</Table.Th>
                              </Table.Tr>
                            </Table.Thead>
                            <Table.Tbody>
                              {recentClosed.map((trade) => (
                                <Table.Tr
                                  key={`${trade.position_id}-${trade.closed_at}`}
                                >
                                  <Table.Td fw={600}>{trade.symbol}</Table.Td>
                                  <Table.Td>{trade.strategy}</Table.Td>
                                  <Table.Td ta="right" className="num">
                                    {formatSignedUsdt(trade.net_pnl_usdt)}
                                  </Table.Td>
                                  <Table.Td ta="right" className="num">
                                    {formatSignedR(trade.r_multiple)}
                                  </Table.Td>
                                  <Table.Td ta="right" className="num">
                                    {`${trade.mfe_r}R / ${trade.mae_r}R`}
                                  </Table.Td>
                                  <Table.Td>{trade.exit_reason}</Table.Td>
                                </Table.Tr>
                              ))}
                            </Table.Tbody>
                          </Table>
                        </Table.ScrollContainer>
                      </Stack>
                    )}

                    {resetError && (
                      <Alert
                        color="red"
                        variant="light"
                        role="alert"
                        icon={<IconAlertTriangle size={16} />}
                      >
                        {resetError}
                      </Alert>
                    )}

                    <Group gap="sm" align="flex-end" wrap="wrap">
                      <NumberInput
                        aria-label="Paper starting float (USDT)"
                        label="Starting float (USDT)"
                        size="xs"
                        w={160}
                        min={5}
                        max={10000}
                        value={startFloat}
                        onChange={setStartFloat}
                      />
                      <Button
                        size="xs"
                        variant="light"
                        color="orange"
                        leftSection={<IconRotateClockwise size={14} />}
                        loading={resetting}
                        disabled={
                          !hasSession ||
                          resetting ||
                          parsedStartFloat === null ||
                          parsedStartFloat < 5 ||
                          parsedStartFloat > 10000
                        }
                        onClick={() => {
                          void handleResetPaper();
                        }}
                      >
                        Reset paper desk
                      </Button>
                    </Group>
                  </Stack>
                );
              }}
            </Loaded>
          </Tabs.Panel>

          <Tabs.Panel value="rules" pt="md">
            <Loaded state={rulesApi.state}>
              {(data) => (
                <Stack gap="md">
                  {data.warning && (
                    <Alert
                      color="yellow"
                      variant="light"
                      role="status"
                      icon={<IconAlertTriangle size={16} />}
                    >
                      {data.warning}
                    </Alert>
                  )}

                  {data.rules.length === 0 ? (
                    <Empty>No spot rules available.</Empty>
                  ) : (
                    <Table.ScrollContainer minWidth={720}>
                      <Table striped highlightOnHover verticalSpacing="xs">
                        <Table.Thead>
                          <Table.Tr>
                            <Table.Th>Symbol</Table.Th>
                            <Table.Th ta="right">Fee / side</Table.Th>
                            <Table.Th ta="right">Round-trip</Table.Th>
                            <Table.Th ta="right">8× Fee target</Table.Th>
                            <Table.Th ta="right">Min quote</Table.Th>
                            <Table.Th ta="right">Min base</Table.Th>
                            <Table.Th ta="right">Qty / Price decimals</Table.Th>
                            <Table.Th>Status</Table.Th>
                          </Table.Tr>
                        </Table.Thead>
                        <Table.Tbody>
                          {data.rules.map((rule) => (
                            <Table.Tr key={rule.symbol}>
                              <Table.Td fw={600}>{rule.symbol}</Table.Td>
                              <Table.Td ta="right" className="num">
                                {formatFeePct(rule.fee_rate, 1)}
                              </Table.Td>
                              <Table.Td ta="right" className="num">
                                {formatFeePct(rule.fee_rate, 2)}
                              </Table.Td>
                              <Table.Td ta="right" className="num">
                                {formatFeePct(rule.fee_rate, 16)}
                              </Table.Td>
                              <Table.Td ta="right" className="num">
                                {formatMinQuoteUsd(rule.min_quote_amount)}
                              </Table.Td>
                              <Table.Td ta="right" className="num">
                                {rule.min_base_amount}
                              </Table.Td>
                              <Table.Td ta="right" className="num">
                                {`${rule.amount_precision} / ${rule.price_precision}`}
                              </Table.Td>
                              <Table.Td>
                                <Badge
                                  size="sm"
                                  variant="light"
                                  color={rule.tradable ? "teal" : "red"}
                                >
                                  {rule.tradable ? "Tradable" : "Halted"}
                                </Badge>
                              </Table.Td>
                            </Table.Tr>
                          ))}
                        </Table.Tbody>
                      </Table>
                    </Table.ScrollContainer>
                  )}
                </Stack>
              )}
            </Loaded>
          </Tabs.Panel>

          <Tabs.Panel value="deposits" pt="md">
            <Loaded state={depositsApi.state}>
              {(data) => (
                <Stack gap="md">
                  <SimpleGrid cols={{ base: 2, sm: 4 }} spacing="md">
                    <Stat
                      label="Time-Weighted Return (TWR)"
                      value={`${data.summary.twr_pct}%`}
                    />
                    <Stat
                      label="Trading P&L"
                      value={formatSignedUsdt(data.summary.trading_pnl_usdt)}
                    />
                    <Stat
                      label="Net Deposits"
                      value={formatUsdt(data.summary.net_deposits_usdt)}
                    />
                    <Stat
                      label="Avg P2P Rate"
                      value={
                        data.summary.avg_ngn_rate
                          ? `${data.summary.avg_ngn_rate} NGN/USDT`
                          : "—"
                      }
                    />
                  </SimpleGrid>

                  <Stack gap="xs">
                    <Group gap="sm" align="flex-end" wrap="wrap">
                      <Stack gap={4}>
                        <Text size="xs" fw={500}>
                          Type
                        </Text>
                        <SegmentedControl
                          size="xs"
                          aria-label="Cashflow type"
                          value={cashflowKind}
                          onChange={(v) => {
                            if (isCashflowKind(v)) setCashflowKind(v);
                          }}
                          data={[
                            { label: "Deposit", value: "deposit" },
                            { label: "Withdrawal", value: "withdrawal" },
                          ]}
                        />
                      </Stack>
                      <NumberInput
                        label="Amount (USDT)"
                        aria-label="Amount (USDT)"
                        size="xs"
                        w={140}
                        min={0}
                        value={amountUsdt}
                        onChange={setAmountUsdt}
                      />
                      <NumberInput
                        label="NGN amount"
                        aria-label="NGN amount"
                        size="xs"
                        w={150}
                        min={0}
                        value={ngnAmount}
                        onChange={setNgnAmount}
                      />
                      <TextInput
                        label="Note"
                        aria-label="Note"
                        size="xs"
                        w={200}
                        value={note}
                        onChange={(e) => {
                          setNote(e.currentTarget.value);
                        }}
                      />
                      <Button
                        size="xs"
                        loading={savingCashflow}
                        disabled={
                          !hasSession ||
                          savingCashflow ||
                          parsedAmount === null ||
                          parsedAmount <= 0
                        }
                        onClick={() => {
                          void handleLogCashflow();
                        }}
                      >
                        Log cashflow
                      </Button>
                    </Group>

                    {effectiveRatePreview && (
                      <Text size="xs" c="dimmed" className="num">
                        {`Effective rate: ${effectiveRatePreview} NGN/USDT`}
                      </Text>
                    )}

                    {cashflowError && (
                      <Alert
                        color="red"
                        variant="light"
                        role="alert"
                        icon={<IconAlertTriangle size={16} />}
                      >
                        {cashflowError}
                      </Alert>
                    )}
                  </Stack>

                  {data.items.length === 0 ? (
                    <Empty>No deposits or withdrawals recorded yet.</Empty>
                  ) : (
                    <Table.ScrollContainer minWidth={660}>
                      <Table striped highlightOnHover verticalSpacing="xs">
                        <Table.Thead>
                          <Table.Tr>
                            <Table.Th>Time (UTC)</Table.Th>
                            <Table.Th>Type</Table.Th>
                            <Table.Th ta="right">Amount (USDT)</Table.Th>
                            <Table.Th ta="right">NGN</Table.Th>
                            <Table.Th ta="right">Eff. Rate</Table.Th>
                            <Table.Th>Note</Table.Th>
                          </Table.Tr>
                        </Table.Thead>
                        <Table.Tbody>
                          {data.items.map((item, idx) => (
                            <Table.Tr key={`${item.time}-${item.kind}-${idx}`}>
                              <Table.Td className="num">
                                {utcLabel(item.time)}
                              </Table.Td>
                              <Table.Td>
                                <Badge
                                  size="sm"
                                  variant="light"
                                  color={
                                    item.kind === "deposit" ? "teal" : "orange"
                                  }
                                >
                                  {item.kind === "deposit"
                                    ? "Deposit"
                                    : "Withdrawal"}
                                </Badge>
                              </Table.Td>
                              <Table.Td ta="right" className="num">
                                {item.amount_usdt}
                              </Table.Td>
                              <Table.Td ta="right" className="num">
                                {item.ngn_amount ?? "—"}
                              </Table.Td>
                              <Table.Td ta="right" className="num">
                                {item.effective_ngn_rate
                                  ? `${item.effective_ngn_rate} NGN/USDT`
                                  : "—"}
                              </Table.Td>
                              <Table.Td>{item.note || "—"}</Table.Td>
                            </Table.Tr>
                          ))}
                        </Table.Tbody>
                      </Table>
                    </Table.ScrollContainer>
                  )}
                </Stack>
              )}
            </Loaded>
          </Tabs.Panel>
        </Tabs>
      </Stack>
    </Card>
  );
}
