import { Badge, Card, Group, Stack, Text, Title } from "@mantine/core";
import {
  IconAlertTriangle,
  IconCircleCheck,
  IconFlame,
} from "@tabler/icons-react";
import { Link } from "react-router-dom";
import type { CalendarEventView, ShockView } from "../../api/types";
import { RelativeTime } from "../../components/ui/Numbers";

const SHOCK = {
  none: { label: "Calm", color: "teal", Icon: IconCircleCheck },
  elevated: { label: "Elevated", color: "yellow", Icon: IconAlertTriangle },
  severe: { label: "Severe", color: "red", Icon: IconFlame },
} as const;

/** The upcoming event the desk will go quiet for: the soonest high-impact one. */
export function nextHighImpact(
  events: CalendarEventView[],
  now: Date,
): CalendarEventView | null {
  const upcoming = events
    .filter(
      (e) => e.impact === "high" && Date.parse(e.scheduled_at) > now.getTime(),
    )
    .sort((a, b) => Date.parse(a.scheduled_at) - Date.parse(b.scheduled_at));
  return upcoming[0] ?? null;
}

export function NextEvent({ event }: { event: CalendarEventView | null }) {
  return (
    <Card data-testid="next-event" h="100%">
      <Stack gap={6}>
        <Text size="sm" c="dimmed" fw={500}>
          Next big news event
        </Text>
        {event === null ? (
          <Text size="sm" c="dimmed">
            No high-impact event in the next 7 days. Open News to refresh the
            calendar.
          </Text>
        ) : (
          <>
            <Text size="xl" fw={700} className="num">
              <RelativeTime iso={event.scheduled_at} />
            </Text>
            <Group gap="xs">
              <Badge size="sm" variant="light" color="gray">
                {event.currency}
              </Badge>
              <Text size="sm">{event.title}</Text>
            </Group>
            <Text size="xs" c="dimmed">
              {event.in_blackout
                ? "New trades on this currency are paused around the event."
                : "The desk pauses new trades on this currency shortly before it."}
            </Text>
          </>
        )}
      </Stack>
    </Card>
  );
}

function ShockLight({ shock }: { shock: ShockView }) {
  const { label, color, Icon } = SHOCK[shock.level];
  return (
    <Stack
      gap={2}
      data-testid={`shock-${shock.currency}`}
      data-level={shock.level}
    >
      <Group gap="xs">
        <Text size="sm" fw={600}>
          {shock.currency}
        </Text>
        <Badge
          size="md"
          variant="light"
          color={color}
          leftSection={<Icon size={14} aria-hidden="true" />}
        >
          {label}
        </Badge>
      </Group>
      {shock.reasons[0] && (
        <Text size="xs" c="dimmed">
          {shock.reasons[0]}
        </Text>
      )}
    </Stack>
  );
}

export function CurrencyShocks({
  base,
  quote,
  pair,
}: {
  base: ShockView;
  quote: ShockView;
  pair: string;
}) {
  return (
    <Card data-testid="currency-shocks" h="100%">
      <Stack gap="sm">
        <Group justify="space-between">
          <Title order={4}>News shock · {pair}</Title>
          <Text component={Link} to="/news" size="xs" c="indigo.4">
            Open News
          </Text>
        </Group>
        <Group gap="xl" align="flex-start">
          <ShockLight shock={base} />
          <ShockLight shock={quote} />
        </Group>
        <Text size="xs" c="dimmed">
          A shock is an unusual burst of news on a currency. Elevated or severe
          makes the desk skip or shrink trades.
        </Text>
      </Stack>
    </Card>
  );
}
