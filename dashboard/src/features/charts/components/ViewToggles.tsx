import { Badge, Group, Switch, Text } from "@mantine/core";
import { SESSION_COLOR, SESSION_LABEL } from "@/utils/sessions";

const KEYS = Object.keys(SESSION_LABEL) as (keyof typeof SESSION_LABEL)[];

/** Switches for the session shading and the news marks, with a colour key for the sessions. */
export function ViewToggles(props: {
  showSessions: boolean;
  showEvents: boolean;
  sessionsDrawn: boolean;
  onSessions: (on: boolean) => void;
  onEvents: (on: boolean) => void;
}) {
  return (
    <Group gap="lg" wrap="wrap" align="center">
      <Switch
        label="Show trading sessions"
        checked={props.showSessions}
        onChange={(e) => {
          props.onSessions(e.currentTarget.checked);
        }}
        aria-label="Show trading sessions"
      />
      <Switch
        label="Show news events"
        checked={props.showEvents}
        onChange={(e) => {
          props.onEvents(e.currentTarget.checked);
        }}
        aria-label="Show news events"
      />
      {props.showSessions && props.sessionsDrawn && (
        <Group gap="xs" aria-label="Session colours">
          {KEYS.map((k) => (
            <Badge
              key={k}
              variant="outline"
              size="sm"
              color="gray"
              leftSection={
                <span
                  aria-hidden="true"
                  style={{
                    width: 10,
                    height: 10,
                    borderRadius: 2,
                    background: SESSION_COLOR[k].replace(/0\.1\d/, "0.6"),
                  }}
                />
              }
            >
              {SESSION_LABEL[k]}
            </Badge>
          ))}
        </Group>
      )}
      {props.showEvents && (
        <Text size="xs" c="dimmed">
          Marks on the chart: !! big news, ! smaller news. The headlines are
          listed under the chart.
        </Text>
      )}
    </Group>
  );
}
