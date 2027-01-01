import { Alert, Badge, Card, SegmentedControl, Stack, Table, Text, Title } from "@mantine/core";
import { useState } from "react";
import { Loaded } from "@/components/States";
import { ScorecardDetail } from "@/features/crypto/components/ScorecardDetail";
import {
  SCORECARD_POLL_MS,
  useCryptoScorecard,
} from "@/features/crypto/hooks/useCryptoScorecard";
import { deskTitle } from "@/features/crypto/utils/autopilot";
import {
  EMPTY_TRADES_TEXT,
  confidenceLabel,
  fmtR,
  fmtCapital,
  fmtMultiple,
  gapSentences,
  pctLabel,
  rColor,
  researchGateNote,
} from "@/features/crypto/utils/scorecard";
import type { CryptoScorecardResponse, CryptoScorecardRow, ScorecardDesk } from "@/types/crypto";

const DASH = "—";

/** Trades the numbers leave out or only estimate, so a trade count can't hide them. */
function GapsNote({ data }: { data: CryptoScorecardResponse }) {
  const lines = gapSentences({
    unpriced: data.unpriced_trades,
    unresolved: data.unresolved,
    estimated: data.rows.reduce((sum, r) => sum + r.estimated_trades, 0),
  });
  if (lines.length === 0) return null;
  return (
    <Alert color="gray" variant="light" role="status" data-testid="scorecard-gaps">
      {lines.map((line) => (
        <Text key={line} size="xs">
          {line}
        </Text>
      ))}
    </Alert>
  );
}

function RText({ value, signed = true }: { value: number | null; signed?: boolean }) {
  const color = signed ? rColor(value) : undefined;
  return (
    <Text size="sm" c={color} data-color={color}>
      {fmtR(value, signed)}
    </Text>
  );
}

function ScorecardTable({
  data,
  showDesk,
  onOpen,
}: {
  data: CryptoScorecardResponse;
  showDesk: boolean;
  onOpen: (row: CryptoScorecardRow) => void;
}) {
  const cap = fmtCapital(data.capital_usdt);
  const gate = fmtMultiple(data.promotion_fee_multiple);
  return (
    <Table.ScrollContainer minWidth={900}>
      <Table highlightOnHover verticalSpacing={6}>
        <Table.Thead>
          <Table.Tr>
            <Table.Th />
            <Table.Th colSpan={8} data-testid="scorecard-group-research">
              Research book (all trades)
            </Table.Th>
            <Table.Th colSpan={4} data-testid="scorecard-group-live">
              Counts for going live (at {cap}, {gate} fee gate)
            </Table.Th>
          </Table.Tr>
          <Table.Tr>
            <Table.Th>Strategy</Table.Th>
            <Table.Th>Trades</Table.Th>
            <Table.Th>Expectancy (R)</Table.Th>
            <Table.Th>Win rate</Table.Th>
            <Table.Th>Avg win (R)</Table.Th>
            <Table.Th>Avg loss (R)</Table.Th>
            <Table.Th>Max drawdown (R)</Table.Th>
            <Table.Th>Longest losing streak</Table.Th>
            <Table.Th>Fee share of R</Table.Th>
            <Table.Th>Trades</Table.Th>
            <Table.Th>Placeable & passes gate at {cap}</Table.Th>
            <Table.Th>{cap} expectancy (R)</Table.Th>
            <Table.Th>Confidence</Table.Th>
          </Table.Tr>
        </Table.Thead>
        <Table.Tbody>
          {data.rows.map((r) => {
            const gateNote = researchGateNote(
              r.research_gate_trades,
              r.refused_at_capital_other,
              cap,
              gate,
            );
            return (
            <Table.Tr
              key={`${r.desk}-${r.strategy}`}
              data-testid={`scorecard-row-${r.desk}-${r.strategy}`}
              style={{ cursor: "pointer" }}
              tabIndex={0}
              onClick={() => {
                onOpen(r);
              }}
              onKeyDown={(e) => {
                if (e.key === "Enter") onOpen(r);
              }}
            >
              <Table.Td>
                <Text size="sm" fw={600}>
                  {r.strategy.replace(/_/g, " ")}
                </Text>
                {r.paused && (
                  <>
                    <Badge color="red" variant="filled" size="sm" data-testid="scorecard-paused">
                      Paused
                    </Badge>
                    {r.pause_reason && (
                      <Text size="xs" c="red">
                        {r.pause_reason}
                      </Text>
                    )}
                  </>
                )}
                {showDesk && (
                  <Text size="xs" c="dimmed">
                    {deskTitle(r.desk)}
                  </Text>
                )}
                {gateNote && (
                  <Text size="xs" c="orange" data-testid="scorecard-research-note">
                    {gateNote}
                  </Text>
                )}
              </Table.Td>
              <Table.Td>{r.research_trades}</Table.Td>
              <Table.Td>
                <RText value={r.research_expectancy_r} />
              </Table.Td>
              <Table.Td>{pctLabel(r.research_win_rate)}</Table.Td>
              <Table.Td>
                <RText value={r.research_avg_win_r} />
              </Table.Td>
              <Table.Td>
                <RText value={r.research_avg_loss_r} />
              </Table.Td>
              <Table.Td>
                <RText value={r.research_max_drawdown_r} signed={false} />
              </Table.Td>
              <Table.Td>{r.research_longest_losing_streak}</Table.Td>
              <Table.Td>{pctLabel(r.fee_share_of_r)}</Table.Td>
              <Table.Td>{r.reality_trades}</Table.Td>
              <Table.Td>{pctLabel(r.placeable_rate)}</Table.Td>
              <Table.Td>
                <RText value={r.reality_expectancy_r} />
              </Table.Td>
              <Table.Td>{confidenceLabel(r.psr, r.trades_needed) || DASH}</Table.Td>
            </Table.Tr>
            );
          })}
        </Table.Tbody>
      </Table>
    </Table.ScrollContainer>
  );
}

export function ScorecardCard({
  refreshKey = 0,
  pollMs = SCORECARD_POLL_MS,
}: {
  refreshKey?: number;
  pollMs?: number;
}) {
  const [desk, setDesk] = useState<ScorecardDesk>("all");
  const [open, setOpen] = useState<CryptoScorecardRow | null>(null);
  const { state } = useCryptoScorecard(desk, refreshKey, pollMs);
  // Show the capital as soon as it is known, falling back to the $20 micro-mode size.
  const capital = state.status === "ready" ? state.data.capital_usdt : 20;
  const cap = fmtCapital(capital);

  return (
    <Card data-testid="scorecard-card">
      <Stack gap="md">
        <Stack gap={2}>
          <Title order={4}>Strategy scorecard</Title>
          <Text size="sm" c="dimmed">
            Judged in R and as if traded on {cap}. Testnet dollar profit is not the goal.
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
              <GapsNote data={data} />
              {data.rows.length === 0 ? (
                <Text size="sm" c="dimmed">
                  {EMPTY_TRADES_TEXT}
                </Text>
              ) : (
                <ScorecardTable data={data} showDesk={desk === "all"} onOpen={setOpen} />
              )}
            </Stack>
          )}
        </Loaded>
      </Stack>
      {open && (
        <ScorecardDetail
          row={open}
          capital={capital}
          curveModel={state.status === "ready" ? state.data.curve_model : null}
          onClose={() => {
            setOpen(null);
          }}
        />
      )}
    </Card>
  );
}
