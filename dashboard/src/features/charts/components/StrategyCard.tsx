import { Badge, Card, Group, Text } from "@mantine/core";
import type { ChartStrategyOption } from "@/types/charts";
import { strategyMeta } from "@/utils/plainEnglish";

/** What the strategy drawn on the chart is, in a few lines. */
export function StrategyCard({ strategy }: { strategy: ChartStrategyOption }) {
  return (
    <Card withBorder radius="md" p="md">
      <Group gap="xs" mb="xs">
        <Text fw={600}>{strategyMeta(strategy.name).title}</Text>
        <Badge variant="light" size="sm">
          {strategy.group}
        </Badge>
        <Badge variant="outline" size="sm">
          {strategy.timeframe}
        </Badge>
      </Group>
      <Text size="sm" mb={4}>
        {strategy.source}
      </Text>
      <Text size="xs" c="dimmed">
        {strategy.summary}
      </Text>
    </Card>
  );
}
