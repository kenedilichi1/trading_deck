import type { RiskPreset } from "@/types/risk";
import {
  Badge,
  Button,
  Card,
  Divider,
  Group,
  SimpleGrid,
  Stack,
  Text,
  Title,
} from "@mantine/core";
import { IconCheck } from "@tabler/icons-react";
import { RISK_PRESETS, formatDollarsAndPct } from "@/utils/riskMath";

/** The three presets with their limits in dollars; the active one is marked. */
export function PresetGrid({
  balance,
  current,
  hasSession,
  busy,
  onChoose,
}: {
  balance: number;
  current: RiskPreset["id"] | "custom";
  hasSession: boolean;
  busy: boolean;
  onChoose: (preset: RiskPreset) => void;
}) {
  return (
    <Stack gap="sm">
      <Title order={4}>Choose a preset</Title>
      <SimpleGrid cols={{ base: 1, md: 3 }} spacing="md">
        {RISK_PRESETS.map((preset) => {
          const active = current === preset.id;
          return (
            <Card
              key={preset.id}
              style={{
                borderColor: active
                  ? "var(--mantine-color-indigo-6)"
                  : undefined,
                borderWidth: active ? 2 : 1,
              }}
            >
              <Stack gap="sm" h="100%" justify="space-between">
                <Stack gap="xs">
                  <Group justify="space-between">
                    <Title order={4}>{preset.name}</Title>
                    {active && (
                      <Badge
                        color="teal"
                        variant="light"
                        leftSection={<IconCheck size={12} />}
                      >
                        Active
                      </Badge>
                    )}
                  </Group>
                  <Text size="xs" c="dimmed">
                    {preset.tagline}
                  </Text>
                  <Divider my={4} />
                  <Stack gap={4}>
                    <Group justify="space-between">
                      <Text size="sm" c="dimmed">
                        Per trade
                      </Text>
                      <Text size="sm" fw={600}>
                        {formatDollarsAndPct(balance, preset.perTradePct)}
                      </Text>
                    </Group>
                    <Group justify="space-between">
                      <Text size="sm" c="dimmed">
                        Per day
                      </Text>
                      <Text size="sm" fw={600}>
                        {formatDollarsAndPct(balance, preset.dailyPct)}
                      </Text>
                    </Group>
                    <Group justify="space-between">
                      <Text size="sm" c="dimmed">
                        Per week
                      </Text>
                      <Text size="sm" fw={600}>
                        {formatDollarsAndPct(balance, preset.weeklyPct)}
                      </Text>
                    </Group>
                    <Group justify="space-between">
                      <Text size="sm" c="dimmed">
                        Stop when down
                      </Text>
                      <Text size="sm" fw={600}>
                        {formatDollarsAndPct(balance, preset.maxDrawdownPct)}
                      </Text>
                    </Group>
                  </Stack>
                </Stack>

                <Button
                  variant={active ? "light" : "filled"}
                  disabled={!hasSession || active || busy}
                  onClick={() => {
                    onChoose(preset);
                  }}
                >
                  {active ? "Currently active" : `Use ${preset.name}`}
                </Button>
              </Stack>
            </Card>
          );
        })}
      </SimpleGrid>
    </Stack>
  );
}
