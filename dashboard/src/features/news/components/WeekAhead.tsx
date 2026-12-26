import { Badge, Card, Group, Stack, Text, Title } from "@mantine/core";
import { RelativeTime } from "@/components/ui/Numbers";
import type { DayBucket } from "@/features/news/types/newsNow";
import { IMPACT_LOOK } from "@/features/news/utils/newsLook";

const hhmm = (iso: string) => {
  const d = new Date(iso);
  return `${String(d.getUTCHours()).padStart(2, "0")}:${String(d.getUTCMinutes()).padStart(2, "0")}`;
};

/** The next seven days of releases, one row per day, big ones standing out. Times are UTC. */
export function WeekAhead({ days, now }: { days: DayBucket[]; now: Date }) {
  const allEmpty = days.every((d) => d.events.length === 0);
  return (
    <Card data-testid="week-ahead">
      <Stack gap="sm">
        <Group justify="space-between">
          <Title order={3}>Week ahead</Title>
          <Text size="xs" c="dimmed">
            Times are UTC
          </Text>
        </Group>
        {allEmpty && (
          <Text size="sm" c="dimmed" data-testid="week-empty">
            No releases scheduled in the next 7 days. Use Import calendar to add
            the release schedule.
          </Text>
        )}
        {!allEmpty && (
          <Stack gap={0}>
            {days.map((d) => (
              <Group
                key={d.day}
                data-testid={`day-${d.day}`}
                align="flex-start"
                wrap="nowrap"
                py="xs"
                style={{
                  borderTop: "1px solid var(--mantine-color-default-border)",
                }}
              >
                <Text
                  size="sm"
                  fw={d.label === "Today" ? 700 : 500}
                  w={82}
                  style={{ flexShrink: 0 }}
                >
                  {d.label}
                </Text>
                {d.events.length === 0 ? (
                  <Text size="sm" c="dimmed">
                    Nothing scheduled
                  </Text>
                ) : (
                  <Stack gap={6} style={{ flex: 1 }}>
                    {d.events.map((e) => {
                      const look = IMPACT_LOOK[e.impact];
                      return (
                        <Group key={e.event_id} gap="xs" wrap="wrap">
                          <Text size="sm" className="num" w={44}>
                            {hhmm(e.scheduled_at)}
                          </Text>
                          <Badge size="sm" variant="light" color="gray">
                            {e.currency}
                          </Badge>
                          <Text size="sm" fw={e.impact === "high" ? 700 : 400}>
                            {e.title}
                          </Text>
                          <Badge
                            size="sm"
                            variant={e.impact === "high" ? "filled" : "light"}
                            color={look.color}
                          >
                            {look.label}
                          </Badge>
                          <Text size="xs" c="dimmed">
                            <RelativeTime iso={e.scheduled_at} now={now} />
                          </Text>
                        </Group>
                      );
                    })}
                  </Stack>
                )}
              </Group>
            ))}
          </Stack>
        )}
      </Stack>
    </Card>
  );
}
