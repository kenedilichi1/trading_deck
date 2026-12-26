import { Button, Card, Group, NumberInput } from "@mantine/core";

/** The balance the dollar limits are worked out on. */
export function BalanceCard({
  draft,
  balance,
  hasSession,
  saving,
  unchanged,
  onDraft,
  onSave,
}: {
  draft: string | number;
  balance: number;
  hasSession: boolean;
  saving: boolean;
  unchanged: boolean;
  onDraft: (value: string | number) => void;
  onSave: () => void;
}) {
  return (
    <Card>
      <Group justify="space-between" align="flex-end" wrap="wrap" gap="md">
        <NumberInput
          label="Account balance for dollar limits"
          description="Used to convert your percentage safety limits into exact dollar amounts."
          prefix="$"
          thousandSeparator=","
          min={1}
          max={100000000}
          value={draft}
          w={260}
          onChange={(v) => {
            onDraft(v === "" ? balance : v);
          }}
        />
        <Group gap="xs">
          <Button
            variant="light"
            loading={saving}
            disabled={!hasSession || unchanged}
            onClick={() => {
              onSave();
            }}
          >
            Update balance
          </Button>
        </Group>
      </Group>
    </Card>
  );
}
