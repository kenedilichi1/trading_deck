import type {
  AutopilotDesk,
  AutopilotState,
  CryptoAutopilotCatalogue,
  CryptoAutopilotDesks,
} from "@/types/crypto";

/** Time left until `nextRunAt` ("1h 05m 15s", "5m 15s", "9s"), "due now" once past, "—" if unknown. */
export function countdownLabel(
  nextRunAt: string | null | undefined,
  now: Date,
): string {
  if (!nextRunAt) return "—";
  const ms = new Date(nextRunAt).getTime() - now.getTime();
  if (Number.isNaN(ms)) return "—";
  if (ms <= 0) return "due now";
  const total = Math.ceil(ms / 1000);
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  const pad = (n: number) => String(n).padStart(2, "0");
  if (h > 0) return `${h}h ${pad(m)}m ${pad(s)}s`;
  if (m > 0) return `${m}m ${pad(s)}s`;
  return `${s}s`;
}

export function deskTitle(desk: AutopilotDesk): string {
  return desk === "testnet" ? "Gate.io Futures Testnet" : "Spot Paper";
}

/** Compact top-bar text for both desks, e.g. "Testnet: Running · Spot: Stopped". */
export function pillLabel(desks: CryptoAutopilotDesks): string {
  const testnet = autopilotStateView(desks.testnet.state).label;
  const spot = autopilotStateView(desks.spot_paper.state).label;
  return `Testnet: ${testnet} · Spot: ${spot}`;
}

export function autopilotStateView(state: AutopilotState): {
  label: string;
  color: string;
} {
  switch (state) {
    case "running":
      return { label: "Running", color: "teal" };
    case "starting":
      return { label: "Starting", color: "blue" };
    case "halted":
      return { label: "Halted", color: "red" };
    case "stopped":
      return { label: "Stopped", color: "gray" };
  }
}

/** Display name of a lane's strategy: the catalogue name, else the spec filename without `.yaml`. */
export function laneStrategyName(
  spec: string,
  desk: AutopilotDesk,
  catalogue: CryptoAutopilotCatalogue | null,
): string {
  const hit = catalogue?.[desk].find((s) => s.spec === spec && !s.error);
  return hit?.name ?? spec.replace(/\.yaml$/, "");
}
