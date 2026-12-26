import { Anchor, Button, Group, Text } from "@mantine/core";
import { notifications } from "@mantine/notifications";
import { IconAlertOctagon, IconPlayerStop } from "@tabler/icons-react";
import { useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../../api/client";

/** Always in the top bar. Stopping is the safe action, so it is one click: no dialog, no hold.
 * Resuming is never done from here; the link goes to the Safety page where CLEAR is typed. */
export function KillSwitchControl({
  run,
  engaged,
  reason,
  search,
  onChanged,
}: {
  run: string | null;
  engaged: boolean;
  reason: string | null;
  search: string;
  onChanged: () => void;
}) {
  const [busy, setBusy] = useState(false);

  if (engaged) {
    return (
      <Group gap="xs" wrap="nowrap" data-testid="kill-state" title={reason ?? undefined}>
        <IconAlertOctagon size={18} color="var(--desk-loss)" aria-hidden="true" />
        <Text size="sm" fw={600} c="red" className="hide-narrow" style={{ whiteSpace: "nowrap" }}>
          Trading stopped
        </Text>
        <Anchor component={Link} to={{ pathname: "/safety", search }} size="sm" style={{ whiteSpace: "nowrap" }}>
          Resume on the Safety page
        </Anchor>
      </Group>
    );
  }

  const stop = async () => {
    if (!run) return;
    setBusy(true);
    try {
      await api.engageKillSwitch(run, "Stopped from the top bar");
      onChanged();
      notifications.show({
        color: "red",
        icon: <IconAlertOctagon size={16} />,
        title: "Trading stopped",
        message: "No new trades will be placed. Open trades keep their stop-loss.",
      });
    } catch (e) {
      notifications.show({
        color: "red",
        title: "Could not stop trading",
        message: `${e instanceof Error ? e.message : String(e)} Open Safety and try again.`,
        autoClose: false,
      });
    } finally {
      setBusy(false);
    }
  };

  return (
    <Button
      color="red"
      size="compact-md"
      leftSection={<IconPlayerStop size={16} />}
      aria-label="Stop trading"
      loading={busy}
      disabled={!run}
      title={run ? "Stop all new trading now. Open trades keep their stop-loss." : "Nothing to stop: no run yet."}
      onClick={() => {
        void stop();
      }}
    >
      <span className="hide-narrow">Stop trading</span>
    </Button>
  );
}
