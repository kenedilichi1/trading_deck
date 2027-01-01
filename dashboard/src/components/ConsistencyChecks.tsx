import { Button, Group, Stack, Text } from "@mantine/core";
import { IconAlertTriangle, IconCheck, IconMinus, IconX } from "@tabler/icons-react";
import { useState } from "react";
import type { ConsistencyCheckView } from "@/types/api";

type Status = ConsistencyCheckView["status"];

const COLOR: Record<Status, string> = { pass: "green", warn: "orange", fail: "red", skipped: "gray" };
const ICON: Record<Status, typeof IconCheck> = {
  pass: IconCheck,
  warn: IconAlertTriangle,
  fail: IconX,
  skipped: IconMinus,
};
const LABEL: Record<ConsistencyCheckView["name"], string> = {
  lookahead: "Look-ahead",
  warmup: "Warm-up",
};
const LOOKAHEAD_FAIL = "Uses future data — this strategy can't be trusted as written.";

function CheckLine({ check }: { check: ConsistencyCheckView }) {
  const [open, setOpen] = useState(false);
  const color = COLOR[check.status];
  const Icon = ICON[check.status];
  const future = check.name === "lookahead" && check.status === "fail";
  return (
    <Stack gap={2} data-testid={`check-${check.name}`} data-color={color} data-status={check.status}>
      <Group gap={6} wrap="nowrap" align="flex-start">
        <Icon size={14} color={`var(--mantine-color-${color}-6)`} aria-hidden />
        <Stack gap={0}>
          <Text size="xs" c={color} fw={600}>
            {LABEL[check.name]}
          </Text>
          {future && (
            <Text size="xs" c={color} fw={600}>
              {LOOKAHEAD_FAIL}
            </Text>
          )}
          <Text size="xs" c="dimmed">
            {check.summary}
          </Text>
        </Stack>
        {check.details.length > 0 && (
          <Button
            variant="subtle"
            size="compact-xs"
            onClick={() => {
              setOpen((o) => !o);
            }}
          >
            {open ? "Hide details" : "Show details"}
          </Button>
        )}
      </Group>
      {open && check.details.length > 0 && (
        <>
          <Stack gap={0} pl={20}>
            {check.details.map((d) => (
              <Text key={d} size="xs" c="dimmed">
                {d}
              </Text>
            ))}
          </Stack>
        </>
      )}
    </Stack>
  );
}

/** One line per look-ahead / warm-up check; renders nothing when there are none. */
export function ConsistencyChecks({ checks }: { checks: ConsistencyCheckView[] }) {
  if (checks.length === 0) return null;
  return (
    <Stack gap={4}>
      {checks.map((c) => (
        <CheckLine key={c.name} check={c} />
      ))}
    </Stack>
  );
}
