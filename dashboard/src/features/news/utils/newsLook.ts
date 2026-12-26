import {
  IconAlertTriangle,
  IconCircleCheck,
  IconFlame,
} from "@tabler/icons-react";
import type { CalendarEventView, NewsItemView } from "@/types/api";
import type { ShockLevel } from "@/features/news/types/newsNow";

/** How each level looks. The icon shape differs per level so colour is never the only signal. */
export const SHOCK_LOOK = {
  none: { label: "Calm", color: "teal", Icon: IconCircleCheck },
  elevated: { label: "Elevated", color: "yellow", Icon: IconAlertTriangle },
  severe: { label: "Severe", color: "red", Icon: IconFlame },
} as const satisfies Record<ShockLevel, unknown>;

export const SEVERITY_LOOK: Record<
  NewsItemView["severity"],
  { label: string; color: string }
> = {
  normal: { label: "Normal", color: "gray" },
  elevated: { label: "Elevated", color: "yellow" },
  severe: { label: "Severe", color: "red" },
};

export const IMPACT_LOOK: Record<
  CalendarEventView["impact"],
  { label: string; color: string }
> = {
  low: { label: "Low", color: "gray" },
  medium: { label: "Medium", color: "yellow" },
  high: { label: "High", color: "red" },
};

/** Only http(s) addresses become links; anything else (javascript:, data:) stays plain text. */
export function safeExternalUrl(url: string): string | null {
  try {
    const u = new URL(url);
    return u.protocol === "http:" || u.protocol === "https:"
      ? u.toString()
      : null;
  } catch {
    return null;
  }
}

/** Hawkish (tightening) or dovish (easing) tone of a central-bank headline, with its score. */
export function toneBadge(score: number): { label: string; color: string } {
  const formatted = `${score >= 0 ? "+" : ""}${score.toFixed(2)}`;
  if (score > 0.1) return { label: `Hawkish ${formatted}`, color: "teal" };
  if (score < -0.1) return { label: `Dovish ${formatted}`, color: "orange" };
  return { label: `Neutral ${formatted}`, color: "gray" };
}
