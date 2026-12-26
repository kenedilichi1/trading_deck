import { screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import type { CalendarEventView } from "@/types/api";
import { weekAhead } from "@/features/news/utils/newsNow";
import { WeekAhead } from "@/features/news/components/WeekAhead";
import { renderAt } from "@tests/support/mockApi";

const ev = (o: Partial<CalendarEventView>): CalendarEventView => ({
  event_id: "e",
  source: "s",
  currency: "USD",
  title: "Non-Farm Payrolls",
  impact: "high",
  scheduled_at: "2026-12-28T13:30:00Z",
  actual: null,
  forecast: null,
  previous: null,
  unit: "",
  in_blackout: false,
  ...o,
});

describe("WeekAhead", () => {
  const now = new Date("2026-12-26T10:00:00Z");
  it("shows seven days, the event in its day with time, currency and impact", () => {
    renderAt(<WeekAhead days={weekAhead([ev({})], now)} now={now} />);
    expect(screen.getAllByTestId(/^day-/)).toHaveLength(7);
    const day = screen.getByTestId("day-2026-12-28");
    expect(day).toHaveTextContent("Mon 28 Dec");
    expect(day).toHaveTextContent("13:30");
    expect(day).toHaveTextContent("USD");
    expect(day).toHaveTextContent("Non-Farm Payrolls");
    expect(within(day).getByText("High")).toBeInTheDocument();
  });
  it("says a quiet day is quiet", () => {
    renderAt(<WeekAhead days={weekAhead([ev({})], now)} now={now} />);
    expect(within(screen.getByTestId("day-2026-12-27")).getByText("Nothing scheduled")).toBeInTheDocument();
  });
});

describe("WeekAhead when the whole week is empty", () => {
  it("says so and what to do", () => {
    const now = new Date("2026-12-26T10:00:00Z");
    renderAt(<WeekAhead days={weekAhead([], now)} now={now} />);
    expect(screen.getByTestId("week-empty")).toHaveTextContent("Import calendar");
    expect(screen.queryAllByTestId(/^day-/)).toHaveLength(0);
  });
});
