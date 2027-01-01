import { Alert, Badge, Button, Card, Group, Modal, Stack, Table, Text, TextInput, Title } from "@mantine/core";
import { useState } from "react";
import { api } from "@/api/client";
import { Loaded } from "@/components/States";
import {
  PAUSES_POLL_MS,
  useCryptoStrategyPauses,
} from "@/features/crypto/hooks/useCryptoStrategyPauses";
import { deskTitle } from "@/features/crypto/utils/autopilot";
import {
  assumedLossText,
  canConfirmResume,
  drawdownText,
  expectancyText,
  holdText,
  NOT_EVALUATED_TEXT,
  pauseRuleText,
  RESUME_WORD,
} from "@/features/crypto/utils/autoPause";
import { fmtR, rColor } from "@/features/crypto/utils/scorecard";
import { when } from "@/utils/format";
import type { CryptoStrategyPauseRow } from "@/types/crypto";

function ResumeModal({
  row,
  onClose,
  onResumed,
}: {
  row: CryptoStrategyPauseRow;
  onClose: () => void;
  onResumed: () => void;
}) {
  const [word, setWord] = useState("");
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const name = row.strategy.replace(/_/g, " ");

  const confirm = async () => {
    if (!canConfirmResume(word, reason)) return;
    setBusy(true);
    setError(null);
    try {
      await api.resumeCryptoStrategy(row.desk, row.strategy, reason.trim());
      onResumed();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal opened onClose={onClose} title={`Resume ${name} on ${deskTitle(row.desk)}`}>
      <Stack gap="sm">
        <Text size="sm">
          Resuming means the strategy can open new trades again; its record restarts from now.
        </Text>
        {row.reason && (
          <Text size="xs" c="dimmed">
            Paused because: {row.reason}
          </Text>
        )}
        <TextInput
          label={`Type ${RESUME_WORD} to confirm`}
          value={word}
          onChange={(e) => {
            setWord(e.currentTarget.value);
          }}
        />
        <TextInput
          label="Reason"
          value={reason}
          onChange={(e) => {
            setReason(e.currentTarget.value);
          }}
        />
        {error && (
          <Alert color="red" variant="light" role="alert">
            {error}
          </Alert>
        )}
        <Group justify="flex-end">
          <Button variant="default" onClick={onClose}>
            Cancel
          </Button>
          <Button
            color="red"
            loading={busy}
            disabled={!canConfirmResume(word, reason)}
            onClick={() => {
              void confirm();
            }}
          >
            Confirm resume
          </Button>
        </Group>
      </Stack>
    </Modal>
  );
}

function Status({ row }: { row: CryptoStrategyPauseRow }) {
  if (row.data_hold && !row.paused) {
    return (
      <Stack gap={0}>
        <Badge color="orange" variant="filled" w="fit-content">
          Held
        </Badge>
        <Text size="xs" c="orange">
          {holdText(row)}
        </Text>
      </Stack>
    );
  }
  if (!row.paused) return <Text size="sm">Active</Text>;
  return (
    <Stack gap={0}>
      <Badge color="red" variant="filled" w="fit-content">
        Paused
      </Badge>
      {row.reason && (
        <Text size="xs" c="red">
          {row.reason}
        </Text>
      )}
      {row.paused_at && (
        <Text size="xs" c="dimmed">
          since {when(row.paused_at)}
        </Text>
      )}
    </Stack>
  );
}

export function AutoPauseCard({
  hasSession,
  refreshKey = 0,
  pollMs = PAUSES_POLL_MS,
  onResumed,
}: {
  hasSession: boolean;
  refreshKey?: number;
  pollMs?: number;
  onResumed?: () => void;
}) {
  const { state, reload } = useCryptoStrategyPauses(refreshKey, pollMs);
  const [target, setTarget] = useState<CryptoStrategyPauseRow | null>(null);

  return (
    <Card data-testid="auto-pause-card">
      <Stack gap="md">
        <Title order={4}>Auto-pause</Title>
        <Loaded state={state}>
          {(data) => (
            <Stack gap="sm">
              <Text size="sm" c="dimmed">
                {pauseRuleText(data.max_drawdown_r, data.min_trades_for_expectancy)}
              </Text>
              {data.attention && (
                <Alert
                  color="orange"
                  variant="light"
                  role="alert"
                  data-testid="auto-pause-attention"
                >
                  {data.attention}
                </Alert>
              )}
              {(data.warnings ?? []).length > 0 && (
                <Alert color="yellow" variant="light" role="status">
                  {(data.warnings ?? []).map((w) => (
                    <Text key={w} size="xs">
                      {w}
                    </Text>
                  ))}
                </Alert>
              )}
              <Table.ScrollContainer minWidth={760}>
                <Table verticalSpacing={6}>
                  <Table.Thead>
                    <Table.Tr>
                      <Table.Th>Strategy</Table.Th>
                      <Table.Th>Status</Table.Th>
                      <Table.Th>Trades since resume</Table.Th>
                      <Table.Th>Cumulative R</Table.Th>
                      <Table.Th>Drawdown</Table.Th>
                      <Table.Th>Expectancy</Table.Th>
                      <Table.Th />
                    </Table.Tr>
                  </Table.Thead>
                  <Table.Tbody>
                    {data.rows.map((r) => (
                      <Table.Tr key={`${r.desk}-${r.strategy}`} data-testid={`auto-pause-row-${r.desk}-${r.strategy}`}>
                        <Table.Td>
                          <Text size="sm" fw={600}>
                            {r.strategy.replace(/_/g, " ")}
                          </Text>
                          <Text size="xs" c="dimmed">
                            {deskTitle(r.desk)}
                          </Text>
                        </Table.Td>
                        <Table.Td>
                          <Status row={r} />
                        </Table.Td>
                        {r.evaluated ? (
                          <>
                            <Table.Td>
                              {r.trades_since_resume}
                              {assumedLossText(r) && (
                                <Text size="xs" c="dimmed">
                                  {assumedLossText(r)}
                                </Text>
                              )}
                            </Table.Td>
                            <Table.Td>
                              <Text size="sm" c={rColor(r.cumulative_r)}>
                                {fmtR(r.cumulative_r)}
                              </Text>
                            </Table.Td>
                            <Table.Td>{drawdownText(r, data.max_drawdown_r)}</Table.Td>
                            <Table.Td>{expectancyText(r, data.min_trades_for_expectancy)}</Table.Td>
                          </>
                        ) : (
                          <Table.Td colSpan={4}>
                            <Text size="xs" c="dimmed">
                              {NOT_EVALUATED_TEXT}
                            </Text>
                          </Table.Td>
                        )}
                        <Table.Td>
                          {r.paused && r.resumable && (
                            <Button
                              size="xs"
                              color="red"
                              variant="light"
                              disabled={!hasSession}
                              onClick={() => {
                                setTarget(r);
                              }}
                            >
                              Resume
                            </Button>
                          )}
                        </Table.Td>
                      </Table.Tr>
                    ))}
                  </Table.Tbody>
                </Table>
              </Table.ScrollContainer>
            </Stack>
          )}
        </Loaded>
      </Stack>
      {target && (
        <ResumeModal
          row={target}
          onClose={() => {
            setTarget(null);
          }}
          onResumed={() => {
            setTarget(null);
            reload();
            onResumed?.();
          }}
        />
      )}
    </Card>
  );
}
