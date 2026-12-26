import { Badge, Card, Group, Stack, Text } from "@mantine/core";
import { dollarsFromPct, formatDollars, formatPct } from "@/utils/riskMath";
import type { RiskPreset } from "@/types/risk";

/** One preset (Very careful, Careful, Standard) with its limits in dollars for this balance. */
export function PresetCard({
  preset,
  balance,
  selected,
  onSelect,
}: {
  preset: RiskPreset;
  balance: number;
  selected: boolean;
  onSelect: () => void;
}) {
  return (
    <Card
      style={{
        cursor: "pointer",
        borderColor: selected ? "var(--mantine-color-indigo-6)" : undefined,
        borderWidth: selected ? 2 : 1,
      }}
      onClick={onSelect}
    >
      <Stack gap="xs">
        <Group justify="space-between">
          <Text fw={600}>{preset.name}</Text>
          {preset.id === "very_careful" && (
            <Badge size="xs" variant="light" color="teal">
              Safe default
            </Badge>
          )}
        </Group>
        <Text size="xs" c="dimmed">
          {preset.tagline}
        </Text>
        <Stack gap={2} mt="xs">
          <Text size="sm">
            Per trade:{" "}
            <strong>
              {formatDollars(dollarsFromPct(balance, preset.perTradePct), {
                exact: true,
              })}
            </strong>{" "}
            <Text span size="xs" c="dimmed">
              ({formatPct(preset.perTradePct)})
            </Text>
          </Text>
          <Text size="sm">
            Per day:{" "}
            <strong>
              {formatDollars(dollarsFromPct(balance, preset.dailyPct), {
                exact: true,
              })}
            </strong>
          </Text>
          <Text size="sm">
            Per week:{" "}
            <strong>
              {formatDollars(dollarsFromPct(balance, preset.weeklyPct), {
                exact: true,
              })}
            </strong>
          </Text>
          <Text size="sm">
            Stop at:{" "}
            <strong>
              {formatDollars(dollarsFromPct(balance, preset.maxDrawdownPct), {
                exact: true,
              })}
            </strong>{" "}
            down
          </Text>
        </Stack>
      </Stack>
    </Card>
  );
}
