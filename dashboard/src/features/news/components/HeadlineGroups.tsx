import { Anchor, Badge, Card, Group, Stack, Text, Title } from "@mantine/core";
import { IconExternalLink } from "@tabler/icons-react";
import { RelativeTime } from "@/components/ui/Numbers";
import type { HeadlineGroup } from "@/features/news/types/newsNow";
import { SEVERITY_LOOK, safeExternalUrl, toneBadge } from "@/features/news/utils/newsLook";

/** Headlines under the currency that issued them, the loudest group first. */
export function HeadlineGroups({ groups }: { groups: HeadlineGroup[] }) {
  return (
    <Stack gap="md">
      {groups.map((g) => (
        <Stack
          key={g.currency}
          gap="xs"
          data-testid={`headline-group-${g.currency}`}
        >
          <Group gap="xs">
            <Title order={4}>
              {g.currency === "General" ? "General" : `${g.currency} issuers`}
            </Title>
            <Badge
              size="sm"
              variant="light"
              color={SEVERITY_LOOK[g.worst].color}
            >
              {g.items.length} {g.items.length === 1 ? "headline" : "headlines"}
            </Badge>
          </Group>
          {g.items.map((item) => {
            const url = safeExternalUrl(item.url);
            const look = SEVERITY_LOOK[item.severity];
            const tone = toneBadge(item.tone_score);
            return (
              <Card key={item.item_id} p="sm" radius="sm">
                <Stack gap={4}>
                  <Group
                    justify="space-between"
                    align="flex-start"
                    wrap="wrap"
                    gap="xs"
                  >
                    {url !== null ? (
                      <Anchor
                        href={url}
                        target="_blank"
                        rel="noopener noreferrer"
                        fw={600}
                        size="sm"
                      >
                        {item.title}{" "}
                        <IconExternalLink
                          size={13}
                          style={{ verticalAlign: "middle" }}
                          aria-hidden="true"
                        />
                      </Anchor>
                    ) : (
                      <Text fw={600} size="sm">
                        {item.title}
                      </Text>
                    )}
                    <Group gap={6} wrap="wrap">
                      <Badge size="xs" variant="light" color={tone.color}>
                        {tone.label}
                      </Badge>
                      <Badge size="sm" variant="light" color={look.color}>
                        {look.label}
                      </Badge>
                    </Group>
                  </Group>
                  <Group gap="xs" wrap="wrap">
                    <Text size="xs" c="dimmed">
                      {item.source} ·{" "}
                      <RelativeTime past iso={item.published_at} />
                    </Text>
                    {item.currencies.map((c) => (
                      <Badge key={c} size="xs" variant="outline">
                        {c}
                      </Badge>
                    ))}
                  </Group>
                </Stack>
              </Card>
            );
          })}
        </Stack>
      ))}
    </Stack>
  );
}
