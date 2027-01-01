import { Alert, Button, Checkbox, Group, List, Loader, Modal, Stack, Text } from "@mantine/core";
import { useEffect, useState } from "react";
import { api } from "@/api/client";
import { deskTitle } from "@/features/crypto/utils/autopilot";
import type {
  AutopilotDesk,
  CryptoAutopilotCatalogueStrategy,
} from "@/types/crypto";

export interface AutopilotStartDialogProps {
  desk: AutopilotDesk;
  busy: boolean;
  /** Plain-text reason the last start was refused, shown as-is. */
  error: string | null;
  onConfirm: (strategies: string[]) => void;
  onClose: () => void;
}

export function AutopilotStartDialog({
  desk,
  busy,
  error,
  onConfirm,
  onClose,
}: AutopilotStartDialogProps) {
  const [catalogue, setCatalogue] = useState<CryptoAutopilotCatalogueStrategy[] | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [ticked, setTicked] = useState<Set<string>>(new Set());

  useEffect(() => {
    let current = true;
    api.getCryptoAutopilotCatalogue().then(
      (all) => {
        if (!current) return;
        const list = all[desk];
        setCatalogue(list);
        setTicked(new Set(list.filter((s) => !s.error).map((s) => s.spec)));
      },
      (e: unknown) => {
        if (current) setLoadError(e instanceof Error ? e.message : String(e));
      },
    );
    return () => {
      current = false;
    };
  }, [desk]);

  const toggle = (spec: string, on: boolean) => {
    setTicked((prev) => {
      const next = new Set(prev);
      if (on) next.add(spec);
      else next.delete(spec);
      return next;
    });
  };

  const chosen = (catalogue ?? []).filter((s) => !s.error && ticked.has(s.spec)).map((s) => s.spec);

  return (
    <Modal opened onClose={onClose} title={`Start ${deskTitle(desk)}`}>
      <Stack gap="md">
        {catalogue === null && loadError === null && <Loader size="sm" />}
        {loadError && (
          <Alert color="red" variant="light" role="alert">
            {loadError}
          </Alert>
        )}
        {catalogue?.length === 0 && (
          <Text size="sm" c="dimmed">
            No strategies are available for this desk.
          </Text>
        )}
        {catalogue?.map((s) => (
          <Checkbox
            key={s.spec}
            checked={!s.error && ticked.has(s.spec)}
            disabled={Boolean(s.error)}
            onChange={(e) => {
              toggle(s.spec, e.currentTarget.checked);
            }}
            label={s.name}
            description={s.error ?? `${s.timeframe} · ${s.pairs.join(", ")}`}
          />
        ))}
        <List size="sm" spacing={2}>
          <List.Item>Testnet and paper only, never live.</List.Item>
          <List.Item>Every order has a stop-loss.</List.Item>
          <List.Item>Stop trading always wins over the autopilot.</List.Item>
          <List.Item>
            One strategy owns each open trade; others on that coin wait until it closes.
          </List.Item>
        </List>
        {error && (
          <Alert color="red" variant="light" role="alert">
            {error}
          </Alert>
        )}
        <Group justify="flex-end">
          <Button variant="default" onClick={onClose}>
            Cancel
          </Button>
          <Button
            loading={busy}
            disabled={chosen.length === 0 || busy}
            onClick={() => {
              onConfirm(chosen);
            }}
          >
            Confirm start
          </Button>
        </Group>
      </Stack>
    </Modal>
  );
}
