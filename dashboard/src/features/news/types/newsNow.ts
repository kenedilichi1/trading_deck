import type { CalendarEventView, NewsItemView } from "@/types/api";

export type ShockLevel = "none" | "elevated" | "severe";

export interface CurrencyShock {
  currency: string;
  level: ShockLevel;
  reasons: string[];
  inBlackout: boolean;
}

export interface BlackoutWindow {
  currency: string;
  event: CalendarEventView;
  state: "active" | "upcoming";
  startsAt: Date;
  endsAt: Date;
}

export interface BlackoutRule {
  impact: "low" | "medium" | "high";
  minutesBefore: number;
  minutesAfter: number;
}

export interface HeadlineGroup {
  currency: string;
  worst: NewsItemView["severity"];
  items: NewsItemView[];
}

export interface DayBucket {
  day: string;
  label: string;
  events: CalendarEventView[];
}
