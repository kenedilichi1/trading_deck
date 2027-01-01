import type {
  AutopilotLaneStatus,
  AutopilotState,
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

export interface LaneGroup {
  title: "Testnet" | "Spot Paper";
  lanes: AutopilotLaneStatus[];
}

/** Lanes grouped by how they execute; empty groups are left out. */
export function groupLanes(lanes: AutopilotLaneStatus[]): LaneGroup[] {
  const groups: LaneGroup[] = [
    {
      title: "Testnet",
      lanes: lanes.filter((l) => l.lane.execution_mode === "testnet"),
    },
    {
      title: "Spot Paper",
      lanes: lanes.filter((l) => l.lane.execution_mode === "spot_paper"),
    },
  ];
  return groups.filter((g) => g.lanes.length > 0);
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
