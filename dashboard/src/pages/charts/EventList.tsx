import { Badge, Card, Group, Stack, Text } from "@mantine/core";
import { utcLabel } from "@/components/ui/Numbers";
import type { ChartEvent } from "@/lib/chartEvents";

/** The headlines behind the "!!" and "!" marks on the chart, so no long text sits on the candles. */
export function EventList({ events }: { events: ChartEvent[] }) {
  if (events.length === 0) return null;
  return (
    <Card data-testid="chart-events">
      <Stack gap="xs">
        <Text fw={600}>News on this chart</Text>
        <Stack component="ul" gap={6} m={0} p={0} style={{ listStyle: "none" }}>
          {events.slice(0, 12).map((e) => (
            <li key={`${e.kind}:${e.time}:${e.title}`}>
              <Group gap="xs" wrap="wrap">
                <Badge
                  size="sm"
                  variant={e.severity === "severe" ? "filled" : "light"}
                  color={e.severity === "severe" ? "red" : "yellow"}
                >
                  {e.severity === "severe" ? "Big" : "Smaller"}
                </Badge>
                <Badge size="sm" variant="light" color="gray">
                  {e.currency}
                </Badge>
                <Text size="sm">{e.title}</Text>
                <Text size="xs" c="dimmed">
                  {utcLabel(e.time)}
                </Text>
              </Group>
            </li>
          ))}
        </Stack>
      </Stack>
    </Card>
  );
}
