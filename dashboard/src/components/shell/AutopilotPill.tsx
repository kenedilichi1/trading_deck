import { Badge } from "@mantine/core";
import { useCryptoAutopilot } from "@/features/crypto/hooks/useCryptoAutopilot";
import { autopilotStateView } from "@/features/crypto/utils/autopilot";

/** Top-bar status of the crypto autopilot; only rendered in the Crypto scope. */
export function AutopilotPill() {
  const { status } = useCryptoAutopilot();
  if (!status) return null;
  const view = autopilotStateView(status.state);
  return (
    <Badge
      data-testid="autopilot-pill"
      color={view.color}
      variant="light"
      title={status.halt_reason ?? undefined}
      style={{ whiteSpace: "nowrap" }}
    >
      Autopilot: {view.label}
    </Badge>
  );
}
