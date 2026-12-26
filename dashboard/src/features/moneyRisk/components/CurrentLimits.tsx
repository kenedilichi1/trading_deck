import { Badge, Group, Paper, Stack, Text } from "@mantine/core";
import { dollarsFromPct, formatDollars, formatPct } from "@/utils/riskMath";

/** "I can lose at most ..." in one sentence, in dollars first. */
export function CurrentLimits({
  balance,
  leverage,
  perTradePct,
  dailyPct,
  weeklyPct,
  ddPct,
}: {
  balance: number;
  leverage: number | null;
  perTradePct: number;
  dailyPct: number;
  weeklyPct: number;
  ddPct: number;
}) {
  return (
    <Paper
      withBorder
      p="lg"
      radius="md"
      bg="var(--mantine-color-default-hover)"
    >
      <Stack gap="xs">
        <Group justify="space-between" wrap="wrap">
          <Text size="sm" fw={600} c="dimmed">
            Your current limits on {formatDollars(balance)}
          </Text>
          <Badge variant="light" color={leverage === null ? "yellow" : "teal"}>
            {leverage === null
              ? "Trading turned off"
              : `Trading on (${leverage}x cap)`}
          </Badge>
        </Group>
        <Text size="lg" fw={500} lh={1.5}>
          I can lose at most{" "}
          <strong>
            {formatDollars(dollarsFromPct(balance, perTradePct), {
              exact: true,
            })}
          </strong>{" "}
          on one trade ·{" "}
          <strong>
            {formatDollars(dollarsFromPct(balance, dailyPct), { exact: true })}
          </strong>{" "}
          in a day ·{" "}
          <strong>
            {formatDollars(dollarsFromPct(balance, weeklyPct), { exact: true })}
          </strong>{" "}
          in a week · if I&apos;m down{" "}
          <strong>
            {formatDollars(dollarsFromPct(balance, ddPct), {
              exact: true,
            })}
          </strong>{" "}
          from my best, stop everything.
        </Text>
        <Text size="xs" c="dimmed">
          Percentages: {formatPct(perTradePct)} per trade ·{" "}
          {formatPct(dailyPct)} per day · {formatPct(weeklyPct)} per week ·{" "}
          {formatPct(ddPct)} total stop.
        </Text>
      </Stack>
    </Paper>
  );
}
