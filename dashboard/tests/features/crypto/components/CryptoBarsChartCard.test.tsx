import { act, fireEvent, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { CryptoBarsChartCard } from "@/features/crypto/components/CryptoBarsChartCard";
import { drawn, resetDrawn } from "@tests/support/chartStub";
import * as fx from "@tests/support/fixtures";
import { mockApi, renderAt } from "@tests/support/mockApi";

beforeEach(() => {
  resetDrawn();
});

afterEach(() => {
  vi.useRealTimers();
});

describe("CryptoBarsChartCard live polling and chart lifecycle", () => {
  it("polls every 5s in Live mode and updates candles in place without remounting the chart", async () => {
    vi.useFakeTimers();

    let callCount = 0;
    const apiMock = mockApi({
      "GET /api/crypto/bars": () => {
        callCount += 1;
        if (callCount === 1) {
          return {
            body: {
              ...fx.cryptoBarsBtc,
              source: "live",
              warning: null,
            },
          };
        }
        return {
          body: {
            ...fx.cryptoBarsBtc,
            source: "live",
            warning: null,
            bars: [
              ...fx.cryptoBarsBtc.bars,
              {
                time: "2024-01-05T12:00:00Z",
                open: "42700.00",
                high: "43100.00",
                low: "42650.00",
                close: "43050.00",
                volume: 310,
              },
            ],
            count: fx.cryptoBarsBtc.bars.length + 1,
          },
        };
      },
    });

    renderAt(<CryptoBarsChartCard />, "/crypto");

    // Flush initial fetch microtasks.
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });

    expect(screen.getByText("LIVE · Gate.io")).toBeInTheDocument();
    expect(drawn.charts).toBe(1);
    expect(drawn.removedCharts).toBe(0);
    expect(drawn.series[0]?.data).toHaveLength(3);
    expect(apiMock).toHaveLength(1);

    // Advance 5 seconds to trigger background poll.
    await act(async () => {
      await vi.advanceTimersByTimeAsync(5_000);
    });

    expect(apiMock).toHaveLength(2);
    // Chart stays mounted so zoom/scroll is preserved across live updates.
    expect(drawn.charts).toBe(1);
    expect(drawn.removedCharts).toBe(0);
    expect(drawn.series[0]?.data).toHaveLength(4);
    expect(screen.getByText(/4 bars/)).toBeInTheDocument();
  });

  it("does not poll in Stored mode", async () => {
    vi.useFakeTimers();

    const apiMock = mockApi({
      "GET /api/crypto/bars": (call: { url: URL }) => {
        const source =
          call.url.searchParams.get("source") === "stored" ? "stored" : "live";
        return {
          body: {
            ...fx.cryptoBarsBtc,
            source,
            warning: null,
          },
        };
      },
    });

    renderAt(<CryptoBarsChartCard />, "/crypto");

    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });
    expect(apiMock).toHaveLength(1);

    // Switch to Stored mode.
    await act(async () => {
      fireEvent.click(screen.getByText("Stored"));
      await vi.advanceTimersByTimeAsync(0);
    });
    expect(screen.getByText("STORED")).toBeInTheDocument();
    const callsAfterSwitch = apiMock.length;

    // Advance 15 seconds — Stored mode must never schedule background polls.
    await act(async () => {
      await vi.advanceTimersByTimeAsync(15_000);
    });
    expect(apiMock).toHaveLength(callsAfterSwitch);
  });

  it("remounts the chart to refit viewport when live feed falls back to stored bars", async () => {
    vi.useFakeTimers();

    let callCount = 0;
    mockApi({
      "GET /api/crypto/bars": () => {
        callCount += 1;
        if (callCount === 1) {
          return {
            body: {
              ...fx.cryptoBarsBtc,
              source: "live",
              warning: null,
            },
          };
        }
        return {
          body: {
            ...fx.cryptoBarsBtc,
            source: "stored",
            warning: "Live Gate.io feed unavailable (timeout); showing stored bars.",
            bars: fx.cryptoBarsBtc.bars.slice(0, 1),
            count: 1,
          },
        };
      },
    });

    renderAt(<CryptoBarsChartCard />, "/crypto");

    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });
    expect(drawn.charts).toBe(1);
    expect(drawn.removedCharts).toBe(0);
    expect(screen.getByText("LIVE · Gate.io")).toBeInTheDocument();

    // 5s later, backend falls back to stored bars while UI mode is still "live".
    await act(async () => {
      await vi.advanceTimersByTimeAsync(5_000);
    });

    expect(screen.getByText("STORED")).toBeInTheDocument();
    expect(
      screen.getByText(/Live Gate\.io feed unavailable \(timeout\)/),
    ).toBeInTheDocument();
    // Chart remounted cleanly so lightweight-charts refits to the shorter stored range.
    expect(drawn.charts).toBe(2);
    expect(drawn.removedCharts).toBe(1);
  });
});
