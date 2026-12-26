import { Card, Group, Skeleton, Stack } from "@mantine/core";

/** Placeholders shaped like the content, so the page does not jump when data arrives. */
function Cards({ count = 4 }: { count?: number }) {
  return (
    <Group grow align="stretch">
      {Array.from({ length: count }, (_, i) => (
        <Card key={i}>
          <Stack gap="xs">
            <Skeleton height={14} width="50%" />
            <Skeleton height={28} width="70%" />
            <Skeleton height={12} width="40%" />
          </Stack>
        </Card>
      ))}
    </Group>
  );
}

function Page() {
  return (
    <Stack gap="lg" aria-busy="true" aria-label="Loading" data-testid="loading">
      <Skeleton height={32} width="30%" />
      <Cards />
      <Skeleton height={240} radius="md" />
    </Stack>
  );
}

/** A chart-shaped placeholder: a title line and a tall block. */
function Chart() {
  return (
    <Card
      aria-busy="true"
      aria-label="Loading chart"
      data-testid="loading-chart"
    >
      <Stack gap="xs">
        <Skeleton height={16} width="40%" />
        <Skeleton height={420} radius="md" />
      </Stack>
    </Card>
  );
}

export const Skeletons = { Cards, Page, Chart };
