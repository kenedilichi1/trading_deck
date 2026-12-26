import { Card, Group, Stack, Text } from "@mantine/core";
import { IconLock } from "@tabler/icons-react";

/** The rules that can never be changed from the dashboard. */
export function FixedRules() {
  return (
    <Card>
      <Stack gap="xs">
        <Group gap={6}>
          <IconLock size={16} />
          <Text size="sm" fw={600}>
            Rules that stay locked for your safety
          </Text>
        </Group>
        <Text size="xs" c="dimmed">
          • Every order must include a stop-loss — this can never be turned off.
        </Text>
        <Text size="xs" c="dimmed">
          • Whether the desk trades real money is set by hand in the safety
          settings file, never from the dashboard.
        </Text>
        <Text size="xs" c="dimmed">
          • Severe market shocks always block new trades automatically.
        </Text>
      </Stack>
    </Card>
  );
}
