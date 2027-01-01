export type DsrColor = "teal" | "red" | "neutral";

/** Teal from 95% (very likely real skill), red under 50% (more likely luck), else neutral. */
export function dsrColor(dsr: number | null): DsrColor {
  if (dsr === null) return "neutral";
  if (dsr >= 0.95) return "teal";
  if (dsr < 0.5) return "red";
  return "neutral";
}

export function dsrText(dsr: number | null): string {
  return dsr === null ? "not enough trials yet" : `${Math.round(dsr * 100)}%`;
}

export function pboText(pbo: number | null, variants: number | null, note: string | null): string {
  if (pbo !== null) {
    return variants === null ? `${Math.round(pbo * 100)}%` : `${Math.round(pbo * 100)}% across ${variants} variants`;
  }
  return note ?? "—";
}
