import { LineChart } from "@mantine/charts";
import { Alert, Badge, Modal, Stack, Table, Text, Title } from "@mantine/core";
import { ErrorNote } from "@/components/States";
import { useStrategyLedger } from "@/features/crypto/hooks/useCryptoScorecard";
import {
  curveSkipSummary,
  EMPTY_TRADES_TEXT,
  exitReasonLabel,
  fmtCapital,
  fmtR,
  fmtUsd,
  laneReasonLabel,
  rColor,
  researchGateBadge,
} from "@/features/crypto/utils/scorecard";
import { deskTitle } from "@/features/crypto/utils/autopilot";
import type { CryptoLedgerTrade, CryptoScorecardRow } from "@/types/crypto";
import { utcLabel } from "@/utils/utcLabel";

function TradeRow({ t, capital }: { t: CryptoLedgerTrade; capital: number }) {
  const badge = researchGateBadge(t.research_gate_multiple);
  return (
    <Table.Tr data-testid={`ledger-row-${t.trade_id}`}>
      <Table.Td>
        {utcLabel(t.opened_at)} → {utcLabel(t.closed_at)}
      </Table.Td>
      <Table.Td>
        {t.symbol}
        {badge && (
          <Badge ml={6} size="xs" color="orange" variant="light">
            {badge}
          </Badge>
        )}
      </Table.Td>
      <Table.Td>{t.side}</Table.Td>
      <Table.Td>
        {t.entry_price} / {t.initial_stop} / {t.exit_price ?? "—"}
      </Table.Td>
      <Table.Td>{exitReasonLabel(t.exit_reason)}</Table.Td>
      <Table.Td>
        <Text size="sm" c={rColor(t.r_multiple)}>
          {fmtR(t.r_multiple)}
        </Text>
      </Table.Td>
      <Table.Td aria-label={`R at ${fmtCapital(capital)}`}>
        <Text size="sm" c={rColor(t.reality.r_multiple)}>
          {fmtR(t.reality.r_multiple)}
        </Text>
      </Table.Td>
      <Table.Td>
        {t.reality.placeable ? (
          <Text size="sm">Yes</Text>
        ) : (
          <>
            <Text size="sm">No</Text>
            {t.reality.reason && (
              <Text size="xs" c="dimmed">
                {laneReasonLabel(t.reality.reason).toLowerCase()}
              </Text>
            )}
          </>
        )}
      </Table.Td>
    </Table.Tr>
  );
}

export function ScorecardDetail({
  row,
  capital,
  curveModel,
  onClose,
}: {
  row: CryptoScorecardRow;
  capital: number;
  curveModel: string | null;
  onClose: () => void;
}) {
  const ledger = useStrategyLedger(row.desk, row.strategy);
  const cap = fmtCapital(capital);
  const data = row.curve.map((p) => ({
    label: utcLabel(p.time),
    equity: Number(p.equity_usdt.toFixed(2)),
  }));
  return (
    <Modal
      opened
      onClose={onClose}
      size="xl"
      title={`${row.strategy.replace(/_/g, " ")} · ${deskTitle(row.desk)}`}
    >
      <Stack gap="md">
        <Title order={5}>{cap} equity curve</Title>
        {data.length > 1 ? (
          <LineChart
            h={200}
            data={data}
            dataKey="label"
            withDots={false}
            series={[{ name: "equity", label: `As if traded on ${cap}`, color: "teal.6" }]}
            valueFormatter={(v) => fmtUsd(v)}
          />
        ) : (
          <Text size="sm" c="dimmed">
            No curve yet. It builds as this strategy's trades close.
          </Text>
        )}
        <Text size="xs" c="dimmed">
          {curveSkipSummary(
            row.curve_trades_taken,
            row.curve_trades_skipped,
            row.curve_skipped,
            cap,
          )}
        </Text>
        {curveModel && (
          <Text size="xs" c="dimmed">
            Curve model: {curveModel}
          </Text>
        )}
        {row.curve_stopped_at && (
          <Alert color="orange" variant="light" role="status">
            The {cap} curve stopped at the drawdown limit on {utcLabel(row.curve_stopped_at)}. Later
            trades are not counted.
          </Alert>
        )}

        <Title order={5}>Recent trades</Title>
        {ledger.state.status === "loading" && <Text size="sm">Loading trades…</Text>}
        {ledger.state.status === "error" && <ErrorNote message={ledger.state.message} />}
        {ledger.state.status === "ready" && ledger.state.data.trades.length === 0 && (
          <Text size="sm" c="dimmed">
            {EMPTY_TRADES_TEXT}
          </Text>
        )}
        {ledger.state.status === "ready" && ledger.state.data.trades.length > 0 && (
          <Table.ScrollContainer minWidth={640}>
            <Table verticalSpacing={4}>
              <Table.Thead>
                <Table.Tr>
                  <Table.Th>Opened → closed</Table.Th>
                  <Table.Th>Pair</Table.Th>
                  <Table.Th>Side</Table.Th>
                  <Table.Th>Entry / stop / exit</Table.Th>
                  <Table.Th>Exit reason</Table.Th>
                  <Table.Th>R</Table.Th>
                  <Table.Th>R at {cap}</Table.Th>
                  <Table.Th>Placeable at {cap}</Table.Th>
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {ledger.state.data.trades.map((t) => (
                  <TradeRow key={t.trade_id} t={t} capital={capital} />
                ))}
              </Table.Tbody>
            </Table>
          </Table.ScrollContainer>
        )}
      </Stack>
    </Modal>
  );
}
