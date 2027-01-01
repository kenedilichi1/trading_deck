import { Badge } from "@mantine/core";
import { useCryptoAutopilot } from "@/features/crypto/hooks/useCryptoAutopilot";
import { pillLabel } from "@/features/crypto/utils/autopilot";

/** Top-bar status of both crypto autopilot desks; only rendered in the Crypto scope. */
export function AutopilotPill() {
  const { desks } = useCryptoAutopilot();
  if (!desks) return null;
  const all = [desks.testnet, desks.spot_paper];
  const reasons = all
    .filter((d) => d.state === "halted" && d.halt_reason)
    .map((d) => d.halt_reason);
  const anyHalted = all.some((d) => d.state === "halted");
  const anyRunning = all.some(
    (d) => d.state === "running" || d.state === "starting",
  );
  const color = anyHalted ? "red" : anyRunning ? "teal" : "gray";
  return (
    <Badge
      data-testid="autopilot-pill"
      color={color}
      variant="light"
      title={reasons.length > 0 ? reasons.join(" | ") : undefined}
      style={{ whiteSpace: "nowrap" }}
    >
      {pillLabel(desks)}
    </Badge>
  );
}
