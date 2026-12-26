import {
  Alert,
  Button,
  Group,
  Modal,
  Stack,
  Table,
  TextInput,
} from "@mantine/core";
import { IconAlertTriangle, IconCheck, IconPower } from "@tabler/icons-react";
import { useState } from "react";
import type { RiskPreview } from "@/types/api";
import { isOnlyEnablingTrading } from "@/utils/riskMath";
import { friendlyChangeValue, friendlyFieldLabel } from "@/features/moneyRisk/utils/riskFields";

export function ChangeModal({
  preview,
  balance,
  busy,
  error,
  onClose,
  onConfirm,
}: {
  preview: RiskPreview;
  balance: number;
  busy: boolean;
  error: string | null;
  onClose: () => void;
  onConfirm: (confirmation: string) => void;
}) {
  const [typed, setTyped] = useState("");
  const enablingOnly = isOnlyEnablingTrading(preview.changes);
  const needsTypedIncrease = preview.increases_risk && !enablingOnly;
  const ready = enablingOnly
    ? typed === preview.required_confirmation
    : needsTypedIncrease
      ? typed === preview.required_confirmation
      : true;

  const submit = () => {
    onConfirm(
      needsTypedIncrease || enablingOnly
        ? typed
        : preview.required_confirmation,
    );
  };

  return (
    <Modal
      opened
      onClose={onClose}
      size="lg"
      title={
        enablingOnly
          ? "Turn trading on?"
          : needsTypedIncrease
            ? "Raise your risk limits?"
            : "Confirm safer limits"
      }
    >
      <Stack gap="md">
        {enablingOnly ? (
          <Alert color="indigo" variant="light" icon={<IconPower size={18} />}>
            You are turning trading on by setting a safety ceiling (leverage
            cap). Your per-trade and daily loss limits are not changing. Because
            this lets the desk place orders, type{" "}
            <strong>{preview.required_confirmation}</strong> below to confirm.
          </Alert>
        ) : needsTypedIncrease ? (
          <Alert
            color="red"
            variant="light"
            icon={<IconAlertTriangle size={18} />}
          >
            These changes allow larger losses than before. Check the before and
            after amounts in dollars below before confirming.
          </Alert>
        ) : (
          <Alert color="teal" variant="light" icon={<IconCheck size={18} />}>
            These changes keep your limits as safe as or safer than before.
          </Alert>
        )}

        <Table withTableBorder striped>
          <Table.Thead>
            <Table.Tr>
              <Table.Th>Limit</Table.Th>
              <Table.Th>Before</Table.Th>
              <Table.Th>After</Table.Th>
            </Table.Tr>
          </Table.Thead>
          <Table.Tbody>
            {preview.changes.map((c) => (
              <Table.Tr key={c.field}>
                <Table.Td fw={500}>
                  {friendlyFieldLabel(c.field, c.label)}
                </Table.Td>
                <Table.Td c="dimmed">
                  {friendlyChangeValue(c.field, c.old, balance)}
                </Table.Td>
                <Table.Td
                  fw={600}
                  c={c.increases_risk && !enablingOnly ? "red" : undefined}
                >
                  {friendlyChangeValue(c.field, c.new, balance)}
                </Table.Td>
              </Table.Tr>
            ))}
          </Table.Tbody>
        </Table>

        {(needsTypedIncrease || enablingOnly) && (
          <TextInput
            label={`Type ${preview.required_confirmation} to confirm`}
            placeholder={preview.required_confirmation}
            value={typed}
            autoComplete="off"
            onChange={(e) => {
              setTyped(e.target.value);
            }}
          />
        )}

        {error && (
          <Alert color="red" variant="light" role="alert">
            {error}
          </Alert>
        )}

        <Group justify="flex-end">
          <Button variant="subtle" onClick={onClose} disabled={busy}>
            Cancel
          </Button>
          <Button
            color={needsTypedIncrease ? "red" : "indigo"}
            loading={busy}
            disabled={!ready}
            onClick={submit}
          >
            {enablingOnly ? "Turn trading on" : "Save changes"}
          </Button>
        </Group>
      </Stack>
    </Modal>
  );
}
