import {
  Badge,
  Card,
  Group,
  SimpleGrid,
  Stack,
  Text,
  Title,
} from "@mantine/core";
import { IconClockPause } from "@tabler/icons-react";
import { RelativeTime } from "@/components/ui/Numbers";
import type { BlackoutWindow, CurrencyShock } from "@/features/news/types/newsNow";
import { SHOCK_LOOK } from "@/features/news/utils/newsLook";

function PauseNote({ window, now }: { window: BlackoutWindow; now: Date }) {
  const active = window.state === "active";
  return (
    <Group gap={6} wrap="nowrap" align="flex-start">
      <IconClockPause
        size={15}
        aria-hidden="true"
        style={{ flexShrink: 0, marginTop: 2 }}
      />
      <Text size="xs">
        {active ? (
          <>
            <strong>New trades paused</strong> around {window.event.title}.
            Resumes <RelativeTime iso={window.endsAt.toISOString()} now={now} />
            .
          </>
        ) : (
          <>
            <strong>Pause starts</strong>{" "}
            <RelativeTime iso={window.startsAt.toISOString()} now={now} />,
            before {window.event.title}.
          </>
        )}
      </Text>
    </Group>
  );
}

/** The state of the news for every currency the desk trades: a light, why, and any pause. */
export function MarketNow({
  shocks,
  windows,
  now,
  checkedAt,
}: {
  shocks: CurrencyShock[];
  windows: BlackoutWindow[];
  now: Date;
  /** When the shock state was last worked out (ISO). */
  checkedAt?: string | null;
}) {
  if (shocks.length === 0) {
    return (
      <Card data-testid="market-now">
        <Text size="sm" c="dimmed">
          No news state yet. Press Refresh feeds to fetch it.
        </Text>
      </Card>
    );
  }
  return (
    <Card data-testid="market-now">
      <Stack gap="sm">
        <Title order={3}>Market now</Title>
        <SimpleGrid
          cols={{ base: 1, sm: 2, lg: shocks.length > 3 ? 4 : shocks.length }}
          spacing="md"
        >
          {shocks.map((s) => {
            const look = SHOCK_LOOK[s.level];
            const mine = windows.filter((w) => w.currency === s.currency);
            const next = mine.find((w) => w.state === "active") ?? mine[0];
            return (
              <Stack
                key={s.currency}
                gap={6}
                data-testid={`shock-light-${s.currency}`}
                data-level={s.level}
              >
                <Group gap="xs">
                  <Text fw={700} size="lg">
                    {s.currency}
                  </Text>
                  <Badge
                    variant="light"
                    color={look.color}
                    size="md"
                    leftSection={<look.Icon size={14} aria-hidden="true" />}
                  >
                    {look.label}
                  </Badge>
                  {s.inBlackout && (
                    <Badge variant="filled" color="red" size="md">
                      Paused
                    </Badge>
                  )}
                </Group>
                <Text size="xs" c="dimmed">
                  {s.reasons[0] ?? "No unusual news."}
                </Text>
                {next && <PauseNote window={next} now={now} />}
              </Stack>
            );
          })}
        </SimpleGrid>
        <Text size="xs" c="dimmed">
          {checkedAt ? (
            <>
              Checked <RelativeTime past iso={checkedAt} now={now} />.{" "}
            </>
          ) : null}
          A shock is an unusual burst of news on a currency. The desk shrinks or
          skips trades when it is Elevated or Severe, and pauses new trades
          around big releases.
        </Text>
      </Stack>
    </Card>
  );
}
