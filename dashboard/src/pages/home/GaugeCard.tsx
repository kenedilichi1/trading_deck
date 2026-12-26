import { Card, Group, Progress, Stack, Text } from "@mantine/core";
import type { LimitGauge } from "../../api/types";
import { HelpTip } from "../../components/HelpTip";
import { dollarsFromPct, formatDollars } from "../../lib/riskMath";

function num(value: string | null | undefined): number | null {
  return value === null || value === undefined ? null : Number(value);
}

/** One loss limit as a bar: how much of the allowance is used, in dollars first. */
export function GaugeCard({
  id,
  title,
  help,
  gauge,
  fallbackLimitDollars,
  remainingMode,
}: {
  id: string;
  title: string;
  help?: string;
  gauge: LimitGauge | null;
  fallbackLimitDollars: number | null;
  remainingMode: "left" | "allowed";
}) {
  const baseline = num(gauge?.baseline);
  const limitPct = num(gauge?.limit_pct);
  const pnl = num(gauge?.pnl);
  const usedRaw = num(gauge?.used_pct);
  const usedPct = usedRaw === null ? 0 : Math.min(100, Math.max(0, usedRaw));

  const limitDollars =
    baseline !== null && limitPct !== null
      ? dollarsFromPct(baseline, limitPct)
      : fallbackLimitDollars;
  const lossSoFar = pnl !== null && pnl < 0 ? Math.abs(pnl) : 0;
  const leftDollars =
    limitDollars !== null ? Math.max(0, limitDollars - lossSoFar) : null;
  const color = usedPct >= 80 ? "red" : usedPct >= 50 ? "yellow" : "teal";
  const exact = (n: number) => formatDollars(n, { exact: true });

  let headline = "Not active yet";
  if (limitDollars !== null && usedRaw !== null) {
    headline =
      remainingMode === "left"
        ? `${exact(leftDollars ?? 0)} of ${exact(limitDollars)} left`
        : `${exact(lossSoFar)} of ${exact(limitDollars)} allowed`;
  } else if (limitDollars !== null) {
    headline =
      remainingMode === "left"
        ? `${exact(limitDollars)} of ${exact(limitDollars)} left`
        : `$0 of ${exact(limitDollars)} allowed`;
  }

  return (
    <Card data-testid={`gauge-${id}`}>
      <Stack gap={6}>
        <Group justify="space-between" wrap="nowrap">
          <Text size="sm" c="dimmed" fw={500}>
            {title}
          </Text>
          {help && <HelpTip text={help} />}
        </Group>
        <Text size="xl" fw={700} className="num">
          {headline}
        </Text>
        <Progress
          value={usedPct}
          color={color}
          size="md"
          radius="xl"
          role="meter"
          aria-label={title}
          aria-valuemin={0}
          aria-valuemax={100}
          aria-valuenow={Math.round(usedPct)}
        />
        <Text size="xs" c="dimmed">
          {Math.round(usedPct)}% of the limit used
          {limitPct !== null ? ` · limit ${limitPct}% of your balance` : ""}
        </Text>
      </Stack>
    </Card>
  );
}
