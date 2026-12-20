import { Alert, Button, Card, Group, Skeleton, Stack, Text, ThemeIcon } from "@mantine/core";
import { IconAlertTriangle, IconInbox } from "@tabler/icons-react";
import type { ReactNode } from "react";
import type { ApiState } from "../lib/useApi";

export function Loading() {
  return (
    <Stack gap="md" aria-label="Loading" data-testid="loading">
      <Skeleton height={28} width="35%" />
      <Group grow>
        <Skeleton height={110} radius="md" />
        <Skeleton height={110} radius="md" />
        <Skeleton height={110} radius="md" />
      </Group>
      <Skeleton height={220} radius="md" />
    </Stack>
  );
}

export function Empty(props: {
  title?: string;
  children: ReactNode;
  actionLabel?: string;
  onAction?: () => void;
}) {
  return (
    <Card withBorder radius="md" padding="xl" ta="center" className="empty-state">
      <Stack align="center" gap="sm">
        <ThemeIcon size={44} radius="xl" variant="light" color="gray">
          <IconInbox size={22} />
        </ThemeIcon>
        {props.title && (
          <Text fw={600} size="lg">
            {props.title}
          </Text>
        )}
        <Text c="dimmed" size="sm" maw={460}>
          {props.children}
        </Text>
        {props.actionLabel && props.onAction && (
          <Button variant="light" onClick={props.onAction} mt="xs">
            {props.actionLabel}
          </Button>
        )}
      </Stack>
    </Card>
  );
}

export function ErrorNote({
  message,
  hint = "Check that the trading desk app is still running, then refresh the page.",
}: {
  message: string;
  hint?: string;
}) {
  return (
    <Alert
      icon={<IconAlertTriangle size={18} />}
      color="red"
      variant="light"
      title="Something went wrong"
      role="alert"
    >
      <Text size="sm">{message}</Text>
      <Text size="xs" c="dimmed" mt={4}>
        What to do: {hint}
      </Text>
    </Alert>
  );
}

export function Loaded<T>({
  state,
  children,
}: {
  state: ApiState<T>;
  children: (data: T) => ReactNode;
}) {
  if (state.status === "loading") return <Loading />;
  if (state.status === "error") return <ErrorNote message={state.message} />;
  return <>{children(state.data)}</>;
}
