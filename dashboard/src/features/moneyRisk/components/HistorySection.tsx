import { Badge, Card, Divider, Group, Stack, Text, Title } from "@mantine/core";
import { IconHistory } from "@tabler/icons-react";
import { api } from "@/api/client";
import type { AuditEntry } from "@/types/api";
import { Empty, Loaded } from "@/components/States";
import { shortDateTime } from "@/utils/plainEnglish";
import { isOnlyEnablingTrading } from "@/utils/riskMath";
import { useApi } from "@/hooks/useApi";
import { friendlyChangeValue, friendlyFieldLabel } from "@/features/moneyRisk/utils/riskFields";

export function HistorySection({
  version,
  balance,
}: {
  version: number;
  balance: number;
}) {
  const { state } = useApi(api.riskAudit, `risk-audit:${version}`);
  return (
    <Card>
      <Stack gap="sm">
        <Group gap="xs">
          <IconHistory size={18} />
          <Title order={4}>Change history</Title>
        </Group>
        <Loaded state={state}>
          {(entries: AuditEntry[]) =>
            entries.length === 0 ? (
              <Empty>
                No limit changes have been saved from the dashboard yet.
              </Empty>
            ) : (
              <Stack gap="xs">
                {entries.map((entry, idx) => (
                  <Stack key={`${entry.time}-${entry.backup}`} gap={4}>
                    {idx > 0 && <Divider />}
                    <Group justify="space-between" wrap="wrap" gap="xs">
                      <Text size="sm" fw={600}>
                        {shortDateTime(entry.time)} UTC
                      </Text>
                      <Badge
                        size="xs"
                        variant="light"
                        color={entry.increases_risk ? "yellow" : "teal"}
                      >
                        {isOnlyEnablingTrading(entry.changes)
                          ? "Turned trading on"
                          : entry.increases_risk
                            ? "Limits raised"
                            : "Limits lowered"}
                      </Badge>
                    </Group>
                    <Stack gap={2}>
                      {entry.changes.map((c) => (
                        <Text key={c.field} size="xs" c="dimmed">
                          <strong>
                            {friendlyFieldLabel(c.field, c.label)}:
                          </strong>{" "}
                          {friendlyChangeValue(c.field, c.old, balance)} →{" "}
                          {friendlyChangeValue(c.field, c.new, balance)}
                        </Text>
                      ))}
                    </Stack>
                  </Stack>
                ))}
              </Stack>
            )
          }
        </Loaded>
      </Stack>
    </Card>
  );
}
