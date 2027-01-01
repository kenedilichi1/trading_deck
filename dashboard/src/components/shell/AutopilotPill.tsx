import { Badge } from "@mantine/core";
import { useCryptoAutopilot } from "@/features/crypto/hooks/useCryptoAutopilot";
import { autopilotStateView, pillLabel } from "@/features/crypto/utils/autopilot";

/** Top-bar status of both crypto autopilot desks; only rendered in the Crypto scope. */
export function AutopilotPill() {
  const { desks } = useCryptoAutopilot();
  if (!desks) return null;
  const halted = [desks.testnet, desks.spot_paper].find((d) => d.halt_reason);
  const anyHalted = [desks.testnet, desks.spot_paper].some(
    (d) => autopilotStateView(d.state).label === "Halted",
  );
  const anyRunning = [desks.testnet, desks.spot_paper].some(
    (d) => d.state === "running" || d.state === "starting",
  );
  const color = anyHalted ? "red" : anyRunning ? "teal" : "gray";
  return (
    <Badge
      data-testid="autopilot-pill"
      color={color}
      variant="light"
      title={halted?.halt_reason ?? undefined}
      style={{ whiteSpace: "nowrap" }}
    >
      {pillLabel(desks)}
    </Badge>
  );
}
