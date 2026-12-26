import {
  Button,
  Card,
  Group,
  Stack,
  Text,
  ThemeIcon,
  Title,
  UnstyledButton,
} from "@mantine/core";
import { IconArrowRight, IconCheck, IconCircle } from "@tabler/icons-react";
import type { Icon } from "@tabler/icons-react";
import { useNavigate } from "react-router-dom";

export interface ChecklistStep {
  done: boolean;
  label: string;
  to: string;
  icon: Icon;
}

/** "What to do next" until setup is done; after that a short row of shortcuts. */
export function Checklist({
  steps,
  shortcuts,
}: {
  steps: ChecklistStep[];
  shortcuts: { label: string; to: string }[];
}) {
  const navigate = useNavigate();
  const setupDone = steps.every((s) => s.done);
  if (setupDone) {
    return (
      <Card>
        <Stack gap="sm">
          <Title order={4}>Quick actions</Title>
          <Group gap="xs">
            {shortcuts.map((s) => (
              <Button
                key={s.to}
                variant="light"
                size="compact-md"
                onClick={() => {
                  void navigate(s.to);
                }}
              >
                {s.label}
              </Button>
            ))}
            <Button
              variant="subtle"
              size="compact-md"
              onClick={() => {
                void navigate("/get-started");
              }}
            >
              Re-run setup
            </Button>
          </Group>
        </Stack>
      </Card>
    );
  }
  const doneCount = steps.filter((s) => s.done).length;
  return (
    <Card>
      <Stack gap="sm">
        <Group justify="space-between">
          <Title order={4}>What to do next</Title>
          <Text size="xs" c="dimmed">
            {doneCount} of {steps.length} done
          </Text>
        </Group>
        <Stack
          gap="xs"
          component="ol"
          m={0}
          p={0}
          style={{ listStyle: "none" }}
        >
          {steps.map((step) => (
            <li key={step.label}>
              <UnstyledButton
                w="100%"
                p="xs"
                style={{
                  borderRadius: 8,
                  border: "1px solid var(--mantine-color-default-border)",
                }}
                onClick={() => {
                  void navigate(step.to);
                }}
              >
                <Group justify="space-between" wrap="nowrap">
                  <Group gap="sm" wrap="nowrap">
                    <ThemeIcon
                      size={26}
                      radius="xl"
                      color={step.done ? "teal" : "gray"}
                      variant={step.done ? "filled" : "light"}
                    >
                      {step.done ? (
                        <IconCheck size={14} aria-label="done" />
                      ) : (
                        <IconCircle size={14} aria-label="not done" />
                      )}
                    </ThemeIcon>
                    <Text
                      size="sm"
                      fw={step.done ? 400 : 600}
                      td={step.done ? "line-through" : undefined}
                      c={step.done ? "dimmed" : undefined}
                    >
                      {step.label}
                    </Text>
                  </Group>
                  <IconArrowRight size={16} opacity={0.5} />
                </Group>
              </UnstyledButton>
            </li>
          ))}
        </Stack>
      </Stack>
    </Card>
  );
}
