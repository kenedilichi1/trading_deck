import {
  Badge,
  Button,
  Card,
  Collapse,
  Group,
  SimpleGrid,
  Stack,
  Text,
} from "@mantine/core";
import { useState } from "react";
import { api } from "@/api/client";
import type { DecisionRow, ReasonView } from "@/types/api";
import { Money, Pips, RelativeTime } from "@/components/ui/Numbers";
import { pipsBetween } from "@/utils/numbers";
import { pairLabel, plainReason, strategyMeta } from "@/utils/plainEnglish";
import { useApi } from "@/hooks/useApi";

const OUTCOME = {
  taken: { color: "teal", label: "Taken" },
  skipped_by_desk: { color: "yellow", label: "Skipped by the desk" },
  blocked_by_risk: { color: "red", label: "Blocked by a safety limit" },
} as const;

function strength(score: number): string {
  return score >= 0.66 ? "strong" : score >= 0.33 ? "moderate" : "weak";
}

function sizeWords(multiplier: string): string | null {
  const m = Number(multiplier);
  if (!Number.isFinite(m) || m >= 1) return null;
  if (m === 0) return "no size";
  if (m === 0.5) return "half the normal size";
  return `${Math.round(m * 100)}% of the normal size`;
}

function headline(d: DecisionRow): string {
  const pair = pairLabel(d.symbol);
  const verb = d.side === "buy" ? "buy" : "sell";
  if (d.outcome === "taken")
    return `${d.side === "buy" ? "Bought" : "Sold"} ${pair}`;
  if (d.outcome === "skipped_by_desk")
    return `The desk skipped a ${verb} on ${pair}`;
  return `Blocked by a safety limit: a ${verb} on ${pair}`;
}

function CaseList({
  title,
  testId,
  items,
  tone,
}: {
  title: string;
  testId: string;
  items: ReasonView[];
  tone: string;
}) {
  return (
    <Stack gap={4} data-testid={testId}>
      <Text
        size="xs"
        fw={700}
        tt="uppercase"
        c={tone}
        style={{ letterSpacing: "0.05em" }}
      >
        {title}
      </Text>
      {items.length === 0 ? (
        <Text size="sm" c="dimmed">
          Nothing recorded.
        </Text>
      ) : (
        items.map((r) => (
          <Text key={`${r.source}:${r.text}`} size="sm">
            {r.text}{" "}
            <Text span size="xs" c="dimmed">
              ({strength(r.score)})
            </Text>
          </Text>
        ))
      )}
    </Stack>
  );
}

function MoneyDetails({
  run,
  decision,
}: {
  run: string;
  decision: DecisionRow;
}) {
  const { state } = useApi(
    () => api.decision(run, decision.id),
    `decision:${run}:${decision.id}`,
  );
  if (state.status === "loading")
    return (
      <Text size="sm" c="dimmed">
        Loading…
      </Text>
    );
  if (state.status === "error")
    return (
      <Text size="sm" c="red">
        {state.message}
      </Text>
    );
  const d = state.data;
  const entry = Number(d.signal.reference_price);
  const stop = Number(d.signal.stop_price);
  const atRisk = d.symbol.endsWith("USD")
    ? d.units * Math.abs(entry - stop)
    : null;
  const realised = d.fills.reduce((sum, f) => sum + Number(f.realized_pnl), 0);
  return (
    <Group gap="xl" data-testid="decision-money" wrap="wrap">
      {atRisk !== null && (
        <Stack gap={0}>
          <Text size="xs" c="dimmed">
            Lost if the stop is hit
          </Text>
          <Text fw={700}>
            <Money value={atRisk} tone="none" />
          </Text>
        </Stack>
      )}
      <Stack gap={0}>
        <Text size="xs" c="dimmed">
          Stop-loss is
        </Text>
        <Text fw={600}>
          <Pips unsigned value={Math.abs(pipsBetween(entry, stop, d.symbol))} />{" "}
          from the entry
        </Text>
      </Stack>
      {d.fills.length > 0 && (
        <Stack gap={0}>
          <Text size="xs" c="dimmed">
            Made or lost so far
          </Text>
          <Text fw={700}>
            <Money value={realised} signed />
          </Text>
        </Stack>
      )}
    </Group>
  );
}

/** One decision, answered in plain words: what the strategy saw for and against, what the safety
 * rules said, and what happened. */
export function DecisionCard({
  decision,
  run,
}: {
  decision: DecisionRow;
  run: string;
}) {
  const [open, setOpen] = useState(false);
  const outcome = OUTCOME[decision.outcome];
  const shrunk =
    decision.outcome === "taken" ? sizeWords(decision.size_multiplier) : null;
  return (
    <Card data-testid="decision-card" data-outcome={decision.outcome}>
      <Stack gap="sm">
        <Group justify="space-between" align="flex-start" wrap="wrap" gap="xs">
          <Stack gap={2}>
            <Group gap="xs">
              <Badge variant="light" color={outcome.color}>
                {outcome.label}
              </Badge>
              <Text fw={600}>{headline(decision)}</Text>
            </Group>
            <Text size="xs" c="dimmed">
              {strategyMeta(decision.strategy).title}
              {shrunk ? ` · the desk traded ${shrunk}` : ""}
            </Text>
          </Stack>
          <Text size="xs" c="dimmed">
            <RelativeTime past iso={decision.time} />
          </Text>
        </Group>

        <SimpleGrid cols={{ base: 1, sm: 3 }} spacing="md">
          <CaseList
            title="The case for"
            testId="bull-case"
            items={decision.bull_case}
            tone="teal"
          />
          <CaseList
            title="The case against"
            testId="bear-case"
            items={decision.bear_case}
            tone="red"
          />
          <Stack gap={4} data-testid="risk-verdict">
            <Text
              size="xs"
              fw={700}
              tt="uppercase"
              style={{ letterSpacing: "0.05em" }}
            >
              Safety verdict
            </Text>
            {decision.reasons.length === 0 ? (
              <Text size="sm" c="dimmed">
                Nothing recorded.
              </Text>
            ) : (
              decision.reasons.map((r) => (
                <Text key={r} size="sm">
                  {plainReason(r)}
                </Text>
              ))
            )}
          </Stack>
        </SimpleGrid>

        <Group>
          <Button
            size="compact-sm"
            variant="subtle"
            onClick={() => {
              setOpen((o) => !o);
            }}
            aria-expanded={open}
          >
            {open ? "Hide the money details" : "Show the money details"}
          </Button>
        </Group>
        <Collapse expanded={open}>
          {open && <MoneyDetails run={run} decision={decision} />}
        </Collapse>
      </Stack>
    </Card>
  );
}
