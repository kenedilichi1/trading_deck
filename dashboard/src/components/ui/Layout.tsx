import { Card, Group, Skeleton, Stack, Text, Title } from "@mantine/core";
import type { ReactNode } from "react";
import { HelpTip } from "@/components/HelpTip";

/** The top of every page: one h1, a plain-words line under it, and the page's actions. */
export function PageHeader({
  title,
  description,
  actions,
  badge,
}: {
  title: string;
  description?: string;
  actions?: ReactNode;
  badge?: ReactNode;
}) {
  return (
    <Group
      justify="space-between"
      align="flex-end"
      wrap="wrap"
      gap="md"
      mb="lg"
    >
      <Stack gap={4}>
        <Group gap="sm">
          <Title order={1}>{title}</Title>
          {badge}
        </Group>
        {description && (
          <Text c="dimmed" size="sm" maw={560}>
            {description}
          </Text>
        )}
      </Stack>
      {actions && <Group gap="sm">{actions}</Group>}
    </Group>
  );
}

/** A metric card: small label, one big number, one line of context. */
export function Stat({
  label,
  value,
  hint,
  loading = false,
  help,
}: {
  label: string;
  value: ReactNode;
  hint?: ReactNode;
  loading?: boolean;
  help?: string;
}) {
  return (
    <Card>
      <Stack gap={6}>
        <Group justify="space-between" wrap="nowrap">
          <Text size="sm" c="dimmed" fw={500}>
            {label}
          </Text>
          {help && <HelpTip text={help} />}
        </Group>
        {loading ? (
          <Skeleton height={30} width="60%" data-testid="stat-loading" />
        ) : (
          <Text size="xl" fw={700} className="num">
            {value}
          </Text>
        )}
        {hint && (
          <Text size="sm" c="dimmed">
            {hint}
          </Text>
        )}
      </Stack>
    </Card>
  );
}
