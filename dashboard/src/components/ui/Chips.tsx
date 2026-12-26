import { Badge, Group, Text, Tooltip } from "@mantine/core";
import {
  IconAlertOctagon,
  IconAlertTriangle,
  IconCircleCheck,
  IconClockPause,
  IconCloudOff,
} from "@tabler/icons-react";
import type { Freshness } from "../../lib/freshness";

export type DeskStatusKind = "ready" | "attention" | "stopped";

const STATUS = {
  ready: { color: "teal", label: "Ready", Icon: IconCircleCheck },
  attention: {
    color: "yellow",
    label: "Needs attention",
    Icon: IconAlertTriangle,
  },
  stopped: { color: "red", label: "Stopped", Icon: IconAlertOctagon },
} as const;

/** The desk's status light. The icon shape differs per state, so it never relies on colour. */
export function StatusChip({
  status,
  label,
}: {
  status: DeskStatusKind;
  label?: string;
}) {
  const { color, label: defaultLabel, Icon } = STATUS[status];
  return (
    <Badge
      variant="light"
      color={color}
      size="md"
      data-testid="status-light"
      data-status={status}
      aria-label={label ?? defaultLabel}
      leftSection={<Icon size={14} aria-hidden="true" />}
    >
      <span className="hide-narrow">{label ?? defaultLabel}</span>
    </Badge>
  );
}

const FRESH = {
  fresh: { color: "teal", label: "Current", Icon: IconCircleCheck },
  closed: { color: "blue", label: "Market closed", Icon: IconClockPause },
  stale: { color: "yellow", label: "Out of date", Icon: IconCloudOff },
} as const;

/** Says whether a price is current, and as of when. Put it next to any number that can be old.
 * `compact` keeps the as-of text in a tooltip, for tight places such as the top bar. */
export function FreshnessChip({
  freshness,
  compact = false,
}: {
  freshness: Freshness;
  compact?: boolean;
}) {
  if (freshness.level === "none") return null;
  const { color, label, Icon } = FRESH[freshness.level];
  const chip = (
    <Badge
      variant="light"
      color={color}
      size="md"
      leftSection={<Icon size={14} aria-hidden="true" />}
      style={{ flexShrink: 0 }}
    >
      {label}
    </Badge>
  );
  return (
    <Group
      gap="xs"
      wrap="wrap"
      data-testid="freshness"
      data-level={freshness.level}
      title={compact ? freshness.text : undefined}
    >
      {compact ? <Tooltip label={freshness.text}>{chip}</Tooltip> : chip}
      {!compact && (
        <Text size="xs" c={freshness.level === "stale" ? "yellow" : "dimmed"}>
          {freshness.text}
        </Text>
      )}
    </Group>
  );
}
