import { Badge, Box, Card, Group, Stack, Text } from "@mantine/core";
import { IconAlertTriangle } from "@tabler/icons-react";
import type { ShockAlertView, ShockView } from "@/api/types";
import { shortDateTime } from "@/lib/plainEnglish";
import { shockColor, shockLabel } from "./helpers";

export function DirectionalBar({
  label,
  score,
  detail,
}: {
  label: string;
  score: number;
  detail?: string;
}) {
  const clamped = Math.max(-1, Math.min(1, score));
  const widthPct = Math.abs(clamped) * 50;
  const isPositive = clamped >= 0;
  const formattedScore = `${clamped >= 0 ? "+" : ""}${clamped.toFixed(2)}`;

  return (
    <Stack gap={4}>
      <Group justify="space-between" wrap="nowrap" gap="xs">
        <Text size="sm" fw={500}>
          {label}
        </Text>
        <Group gap="xs" wrap="nowrap">
          {detail && (
            <Text size="xs" c="dimmed">
              {detail}
            </Text>
          )}
          <Text
            size="xs"
            fw={600}
            c={clamped > 0.05 ? "teal" : clamped < -0.05 ? "red" : "dimmed"}
          >
            {formattedScore}
          </Text>
        </Group>
      </Group>
      <Box
        role="meter"
        aria-label={`${label} score`}
        aria-valuemin={-1}
        aria-valuemax={1}
        aria-valuenow={Number(clamped.toFixed(2))}
        style={{
          position: "relative",
          height: 8,
          borderRadius: 999,
          backgroundColor: "var(--mantine-color-default-border)",
          overflow: "hidden",
        }}
      >
        <Box
          style={{
            position: "absolute",
            left: "50%",
            top: 0,
            bottom: 0,
            width: 1,
            backgroundColor: "var(--mantine-color-dimmed)",
            opacity: 0.5,
          }}
        />
        {widthPct > 0 && (
          <Box
            style={{
              position: "absolute",
              top: 0,
              bottom: 0,
              left: isPositive ? "50%" : `${50 - widthPct}%`,
              width: `${widthPct}%`,
              backgroundColor: isPositive
                ? "var(--mantine-color-teal-6)"
                : "var(--mantine-color-red-6)",
              borderRadius: 999,
            }}
          />
        )}
      </Box>
    </Stack>
  );
}

export function ShockCard({
  shock,
  inBlackout,
}: {
  shock: ShockView;
  inBlackout: boolean;
}) {
  return (
    <Card withBorder p="md" data-testid={`shock-card-${shock.currency}`}>
      <Stack gap="xs">
        <Group justify="space-between" align="center">
          <Group gap="xs">
            <Text fw={700} size="lg">
              {shock.currency}
            </Text>
            <Badge color={shockColor(shock.level)} variant="light">
              {shockLabel(shock.level)}
            </Badge>
          </Group>
          {inBlackout && (
            <Badge color="red" variant="filled">
              BLACKOUT
            </Badge>
          )}
        </Group>
        {shock.reasons.length === 0 ? (
          <Text size="sm" c="dimmed">
            No active shock triggers.
          </Text>
        ) : (
          <Stack component="ul" gap={4} m={0} pl="md">
            {shock.reasons.map((reason) => (
              <Text component="li" key={reason} size="sm">
                {reason}
              </Text>
            ))}
          </Stack>
        )}
        <Text size="xs" c="dimmed">
          Checked {shortDateTime(shock.evaluated_at)} UTC
        </Text>
      </Stack>
    </Card>
  );
}

export function RecentAlertsCard({ alerts }: { alerts: ShockAlertView[] }) {
  if (alerts.length === 0) return null;
  return (
    <Card withBorder p="md">
      <Stack gap="xs">
        <Group gap="xs">
          <IconAlertTriangle size={18} />
          <Text fw={600} size="sm">
            Recent shock alerts
          </Text>
        </Group>
        <Stack gap="xs">
          {alerts.map((alert) => (
            <Group
              key={alert.alert_id}
              justify="space-between"
              wrap="wrap"
              gap="xs"
            >
              <Group gap="xs" wrap="wrap">
                <Badge
                  size="sm"
                  color={shockColor(alert.level)}
                  variant="light"
                >
                  {alert.currency} · {shockLabel(alert.level)}
                </Badge>
                <Text size="sm">
                  {alert.reasons.join("; ") || "Shock detected"}
                </Text>
              </Group>
              <Text size="xs" c="dimmed">
                {shortDateTime(alert.triggered_at)} UTC
                {alert.dispatched_at ? " · Sent" : ""}
              </Text>
            </Group>
          ))}
        </Stack>
      </Stack>
    </Card>
  );
}
