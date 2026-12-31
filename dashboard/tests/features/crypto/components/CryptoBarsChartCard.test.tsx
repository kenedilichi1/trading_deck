import { act, fireEvent, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { CryptoBarsChartCard } from "@/features/crypto/components/CryptoBarsChartCard";
import { drawn, resetDrawn } from "@tests/support/chartStub";
import * as fx from "@tests/support/fixtures";
import { mockApi, renderAt } from "@tests/support/mockApi";

type Listener = (ev: MessageEvent<string>) => void;

class FakeEventSource {
  static instances: FakeEventSource[] = [];
  readonly url: string;
  closed = false;
  onerror: ((ev: Event) => void) | null = null;
  private readonly listeners = new Map<string, Set<Listener>>();

  constructor(url: string) {
    this.url = url;
    FakeEventSource.instances.push(this);
  }

  addEventListener(type: string, listener: Listener): void {
    const bucket = this.listeners.get(type) ?? new Set<Listener>();
    bucket.add(listener);
    this.listeners.set(type, bucket);
  }

  removeEventListener(type: string, listener: Listener): void {
    this.listeners.get(type)?.delete(listener);
  }

  close(): void {
    this.closed = true;
  }

  emit(type: string, payload: unknown): void {
    const event = new MessageEvent<string>(type, {
      data: JSON.stringify(payload),
    });
    for (const listener of this.listeners.get(type) ?? []) {
      listener(event);
    }
  }

  triggerError(): void {
    this.onerror?.(new Event("error"));
  }
}

interface CandlePoint {
  time: number;
  open: number;
  high: number;
  low: number;
  close: number;
}

let originalEventSource: typeof EventSource | undefined;

beforeEach(() => {
  resetDrawn();
  FakeEventSource.instances = [];
  originalEventSource = globalThis.EventSource;
  Object.defineProperty(globalThis, "EventSource", {
    configurable: true,
    writable: true,
    value: FakeEventSource,
  });
});

afterEach(() => {
  vi.restoreAllMocks();
  vi.useRealTimers();
  if (originalEventSource === undefined) {
    Reflect.deleteProperty(globalThis, "EventSource");
  } else {
    Object.defineProperty(globalThis, "EventSource", {
      configurable: true,
      writable: true,
      value: originalEventSource,
    });
  }
});

describe("CryptoBarsChartCard Gate.io SSE streaming and chart lifecycle", () => {
  it("opens SSE stream in Live mode, updates quote and mutates forming candle in place without remounting", async () => {
    vi.useFakeTimers();

    mockApi({
      "GET /api/crypto/bars": {
        body: {
          ...fx.cryptoBarsBtc,
          source: "live",
          warning: null,
        },
      },
    });

    renderAt(<CryptoBarsChartCard />, "/crypto");

    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });

    expect(FakeEventSource.instances).toHaveLength(1);
    const stream = FakeEventSource.instances[0];
    expect(stream?.url).toBe("/api/crypto/stream?symbol=BTCUSDT");
    expect(screen.getByText("Connecting…")).toBeInTheDocument();
    expect(drawn.charts).toBe(1);
    expect(drawn.removedCharts).toBe(0);
    expect(drawn.series[0]?.data).toHaveLength(3);

    // Connected status flips badge to teal "Streaming from Gate.io".
    act(() => {
      stream?.emit("status", { state: "connected", symbol: "BTCUSDT" });
    });
    expect(screen.getByText("Streaming from Gate.io")).toBeInTheDocument();

    // Incoming tick inside current H4 bucket (2024-01-05T00:00:00Z..04:00:00Z) updates forming candle in place.
    act(() => {
      stream?.emit("tick", {
        time: "2024-01-05T01:30:00Z",
        last: "64950.50",
        bid: "64950.00",
        ask: "64951.00",
      });
    });

    expect(drawn.charts).toBe(1);
    expect(drawn.removedCharts).toBe(0);
    expect(drawn.series[0]?.data).toHaveLength(3);
    const forming = drawn.series[0]?.data.at(-1) as CandlePoint | undefined;
    expect(forming).toMatchObject({
      open: 64250,
      high: 64950.5,
      low: 64000,
      close: 64950.5,
    });
    expect(screen.getByLabelText("Live price")).toHaveTextContent("64950.50");
    expect(screen.getByText(/Bid 64950\.00 · Ask 64951\.00/)).toBeInTheDocument();
  });

  it("appends a new candle cleanly when a tick crosses into the next timeframe bucket", async () => {
    vi.useFakeTimers();

    mockApi({
      "GET /api/crypto/bars": {
        body: {
          ...fx.cryptoBarsBtc,
          source: "live",
          warning: null,
        },
      },
    });

    renderAt(<CryptoBarsChartCard />, "/crypto");

    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });

    const stream = FakeEventSource.instances[0];
    expect(drawn.charts).toBe(1);
    expect(drawn.series[0]?.data).toHaveLength(3);

    // Next H4 bucket starts at 2024-01-05T04:00:00Z.
    act(() => {
      stream?.emit("tick", {
        time: "2024-01-05T04:05:00Z",
        last: "65120.00",
        bid: "65119.50",
        ask: "65120.50",
      });
    });

    expect(drawn.charts).toBe(1);
    expect(drawn.removedCharts).toBe(0);
    expect(drawn.series[0]?.data).toHaveLength(4);
    const nextCandle = drawn.series[0]?.data.at(-1) as CandlePoint | undefined;
    expect(nextCandle).toMatchObject({
      open: 65120,
      high: 65120,
      low: 65120,
      close: 65120,
    });
    expect(screen.getByText(/4 bars/)).toBeInTheDocument();
    expect(screen.getByText(/5 Jan 04:00 UTC/)).toBeInTheDocument();
  });

  it("shows Stream retrying badge and alert on retrying status and clears on connected recovery", async () => {
    vi.useFakeTimers();

    mockApi({
      "GET /api/crypto/bars": {
        body: {
          ...fx.cryptoBarsBtc,
          source: "live",
          warning: null,
        },
      },
    });

    renderAt(<CryptoBarsChartCard />, "/crypto");

    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });

    const stream = FakeEventSource.instances[0];
    act(() => {
      stream?.emit("status", {
        state: "retrying",
        error: "Gate.io websocket disconnected",
      });
    });

    expect(screen.getByText("Stream retrying")).toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent(
      /Gate\.io websocket disconnected/,
    );

    act(() => {
      stream?.emit("status", { state: "connected", symbol: "BTCUSDT" });
    });

    expect(screen.getByText("Streaming from Gate.io")).toBeInTheDocument();
    expect(
      screen.queryByText(/Gate\.io websocket disconnected/),
    ).not.toBeInTheDocument();
  });

  it("closes old EventSource and opens a new stream when switching symbol", async () => {
    vi.useFakeTimers();

    mockApi({
      "GET /api/crypto/bars": (call: { url: URL }) => {
        const sym = call.url.searchParams.get("symbol") ?? "BTCUSDT";
        return {
          body:
            sym === "ETHUSDT"
              ? { ...fx.cryptoBarsEth, symbol: "ETHUSDT", timeframe: "H4", source: "live" }
              : { ...fx.cryptoBarsBtc, source: "live" },
        };
      },
    });

    renderAt(<CryptoBarsChartCard />, "/crypto");

    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });

    expect(FakeEventSource.instances).toHaveLength(1);
    const btcStream = FakeEventSource.instances[0];
    expect(btcStream?.url).toBe("/api/crypto/stream?symbol=BTCUSDT");
    expect(btcStream?.closed).toBe(false);

    await act(async () => {
      fireEvent.click(screen.getByText("ETHUSDT"));
      await vi.advanceTimersByTimeAsync(0);
    });

    expect(btcStream?.closed).toBe(true);
    expect(FakeEventSource.instances).toHaveLength(2);
    const ethStream = FakeEventSource.instances[1];
    expect(ethStream?.url).toBe("/api/crypto/stream?symbol=ETHUSDT");
    expect(ethStream?.closed).toBe(false);
  });

  it("closes EventSource and stops background resyncs when switching to Stored mode", async () => {
    vi.useFakeTimers();

    const apiMock = mockApi({
      "GET /api/crypto/market-map": { body: fx.cryptoMarketMap },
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
    const barCalls = () =>
      apiMock.filter((c) => c.url.pathname === "/api/crypto/bars");

    renderAt(<CryptoBarsChartCard />, "/crypto");

    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });
    expect(barCalls()).toHaveLength(1);
    expect(FakeEventSource.instances).toHaveLength(1);
    const liveStream = FakeEventSource.instances[0];
    expect(liveStream?.closed).toBe(false);

    // Switch to Stored mode.
    await act(async () => {
      fireEvent.click(screen.getByText("Stored"));
      await vi.advanceTimersByTimeAsync(0);
    });
    expect(screen.getByText("STORED")).toBeInTheDocument();
    expect(liveStream?.closed).toBe(true);
    expect(FakeEventSource.instances).toHaveLength(1);
    const callsAfterSwitch = barCalls().length;

    // Advance 60 seconds — Stored mode must never open SSE or schedule resyncs.
    await act(async () => {
      await vi.advanceTimersByTimeAsync(60_000);
    });
    expect(barCalls()).toHaveLength(callsAfterSwitch);
    expect(FakeEventSource.instances).toHaveLength(1);
  });

  it("resyncs live bars every 30s in place without remounting and remounts on live-to-stored fallback", async () => {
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
        if (callCount === 2) {
          return {
            body: {
              ...fx.cryptoBarsBtc,
              source: "live",
              warning: null,
              bars: [
                ...fx.cryptoBarsBtc.bars,
                {
                  time: "2024-01-05T04:00:00Z",
                  open: "64600.00",
                  high: "65100.00",
                  low: "64550.00",
                  close: "65050.00",
                  volume: 1710,
                },
              ],
              count: fx.cryptoBarsBtc.bars.length + 1,
            },
          };
        }
        return {
          body: {
            ...fx.cryptoBarsBtc,
            source: "stored",
            warning:
              "Live Gate.io feed unavailable (timeout); showing stored bars.",
            bars: fx.cryptoBarsBtc.bars.slice(0, 1),
            count: 1,
          },
        };
      },
    });

    const barCalls = () =>
      apiMock.filter((c) => c.url.pathname === "/api/crypto/bars");

    renderAt(<CryptoBarsChartCard />, "/crypto");

    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });

    expect(barCalls()).toHaveLength(1);
    expect(drawn.charts).toBe(1);
    expect(drawn.removedCharts).toBe(0);
    expect(drawn.series[0]?.data).toHaveLength(3);

    // No resync yet at 10s.
    await act(async () => {
      await vi.advanceTimersByTimeAsync(10_000);
    });
    expect(barCalls()).toHaveLength(1);

    // At 30s total, background resync merges live bars in place without remounting.
    await act(async () => {
      await vi.advanceTimersByTimeAsync(20_000);
    });
    expect(barCalls()).toHaveLength(2);
    expect(drawn.charts).toBe(1);
    expect(drawn.removedCharts).toBe(0);
    expect(drawn.series[0]?.data).toHaveLength(4);
    expect(screen.getByText(/4 bars/)).toBeInTheDocument();

    // Another 30s later, backend falls back to stored bars -> chart remounts cleanly.
    await act(async () => {
      await vi.advanceTimersByTimeAsync(30_000);
    });
    expect(barCalls()).toHaveLength(3);
    expect(screen.getByText("STORED")).toBeInTheDocument();
    expect(
      screen.getByText(/Live Gate\.io feed unavailable \(timeout\)/),
    ).toBeInTheDocument();
    expect(drawn.charts).toBe(2);
    expect(drawn.removedCharts).toBe(1);
  });

  it("ignores early SSE ticks until initial REST bars load so CandleChart never fits on 1 bar", async () => {
    vi.useFakeTimers();

    let resolveBars: ((value: Response) => void) | null = null;
    vi.spyOn(globalThis, "fetch").mockImplementation((input) => {
      const url =
        typeof input === "string"
          ? input
          : input instanceof URL
            ? input.toString()
            : input.url;
      if (url.includes("/api/crypto/market-map")) {
        return Promise.resolve(
          new Response(JSON.stringify(fx.cryptoMarketMap), {
            status: 200,
            headers: { "content-type": "application/json" },
          }),
        );
      }
      return new Promise<Response>((resolve) => {
        resolveBars = resolve;
      });
    });

    renderAt(<CryptoBarsChartCard />, "/crypto");

    expect(FakeEventSource.instances).toHaveLength(1);
    const stream = FakeEventSource.instances[0];

    // Tick arrives before initial REST bars finish loading.
    act(() => {
      stream?.emit("tick", {
        time: "2024-01-05T01:00:00Z",
        last: "64700.00",
        bid: "64699.50",
        ask: "64700.50",
      });
    });

    // Chart has not mounted with a single synthetic bar.
    expect(drawn.charts).toBe(0);

    // Now resolve the initial REST response with 3 full bars.
    await act(async () => {
      resolveBars?.(
        new Response(
          JSON.stringify({
            ...fx.cryptoBarsBtc,
            source: "live",
            warning: null,
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      );
      await vi.advanceTimersByTimeAsync(0);
    });

    expect(drawn.charts).toBe(1);
    expect(drawn.series[0]?.data).toHaveLength(3);
    expect(screen.getByText("Streaming from Gate.io")).toBeInTheDocument();
    expect(screen.getByLabelText("Live price")).toHaveTextContent("64700.00");
  });

  it("keeps EventSource open across timeframe switch and buckets ticks into the new M15 timeframe", async () => {
    vi.useFakeTimers();

    mockApi({
      "GET /api/crypto/bars": (call: { url: URL }) => {
        const tf = call.url.searchParams.get("timeframe") ?? "H4";
        if (tf === "M15") {
          return {
            body: {
              symbol: "BTCUSDT",
              timeframe: "M15",
              digits: 2,
              source: "live",
              warning: null,
              count: 1,
              bars: [
                {
                  time: "2024-01-05T00:00:00Z",
                  open: "64000.00",
                  high: "64100.00",
                  low: "63950.00",
                  close: "64050.00",
                  volume: 100,
                },
              ],
            },
          };
        }
        return {
          body: {
            ...fx.cryptoBarsBtc,
            timeframe: tf,
            source: "live",
            warning: null,
          },
        };
      },
    });

    renderAt(<CryptoBarsChartCard />, "/crypto");

    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });
    expect(FakeEventSource.instances).toHaveLength(1);
    const stream = FakeEventSource.instances[0];

    // Switch timeframe H4 -> M15 without changing symbol.
    await act(async () => {
      fireEvent.click(screen.getByText("M15"));
      await vi.advanceTimersByTimeAsync(0);
    });

    // Same EventSource remains open (no reconnect needed for same symbol).
    expect(FakeEventSource.instances).toHaveLength(1);
    expect(stream?.closed).toBe(false);

    // Tick at 00:20Z is a NEW M15 bucket (00:15Z), whereas in H4 it would have stayed in 00:00Z.
    act(() => {
      stream?.emit("tick", {
        time: "2024-01-05T00:20:00Z",
        last: "64250.00",
        bid: "64249.50",
        ask: "64250.50",
      });
    });

    const latestSeries = drawn.series.at(-1);
    expect(latestSeries?.data).toHaveLength(2);
    expect(latestSeries?.data.at(-1)).toMatchObject({
      time: Date.parse("2024-01-05T00:15:00Z") / 1000,
      close: 64250,
    });
  });

  it("ignores late events from a closed EventSource after switching symbols", async () => {
    vi.useFakeTimers();

    mockApi({
      "GET /api/crypto/bars": (call: { url: URL }) => {
        const sym = call.url.searchParams.get("symbol") ?? "BTCUSDT";
        return {
          body: {
            ...(sym === "ETHUSDT" ? fx.cryptoBarsEth : fx.cryptoBarsBtc),
            symbol: sym,
            source: "live",
            warning: null,
          },
        };
      },
    });

    renderAt(<CryptoBarsChartCard />, "/crypto");

    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });
    const btcStream = FakeEventSource.instances[0];

    await act(async () => {
      fireEvent.click(screen.getByText("ETHUSDT"));
      await vi.advanceTimersByTimeAsync(0);
    });
    const ethStream = FakeEventSource.instances[1];
    act(() => {
      ethStream?.emit("status", { state: "connected", symbol: "ETHUSDT" });
    });

    // Simulate a late queued tick arriving on the already-closed BTC stream.
    act(() => {
      btcStream?.emit("tick", {
        time: "2024-01-05T01:00:00Z",
        last: "99999.99",
        bid: "99999.50",
        ask: "100000.50",
      });
    });

    // ETH chart and price readout must be untouched by the stale BTC tick.
    const latestSeries = drawn.series.at(-1);
    expect(latestSeries?.data.at(-1)).toMatchObject({
      close: Number(fx.cryptoBarsEth.bars.at(-1)?.close),
    });
    expect(screen.getByText("Streaming from Gate.io")).toBeInTheDocument();
    expect(screen.getByLabelText("Live price")).not.toHaveTextContent(
      "99999.99",
    );
  });

  it("does not mutate STORED fallback bars on SSE ticks and hides the Live price label", async () => {
    vi.useFakeTimers();

    mockApi({
      "GET /api/crypto/bars": {
        body: {
          ...fx.cryptoBarsBtc,
          source: "stored",
          warning: "Live Gate.io feed unavailable; showing stored bars.",
        },
      },
    });

    renderAt(<CryptoBarsChartCard />, "/crypto");

    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });

    expect(screen.getByText("STORED")).toBeInTheDocument();
    expect(screen.queryByLabelText("Live price")).not.toBeInTheDocument();
    expect(drawn.series[0]?.data).toHaveLength(3);

    // Incoming SSE tick must NOT append a multi-day gap candle onto stored fallback bars.
    const stream = FakeEventSource.instances[0];
    act(() => {
      stream?.emit("tick", {
        time: "2026-12-30T12:00:00Z",
        last: "95000.00",
        bid: "94999.50",
        ask: "95000.50",
      });
    });

    expect(drawn.series[0]?.data).toHaveLength(3);
    expect(screen.queryByLabelText("Live price")).not.toBeInTheDocument();
  });

  it("closes EventSource and clears the 30s resync interval on unmount", async () => {
    vi.useFakeTimers();

    const apiMock = mockApi({
      "GET /api/crypto/market-map": { body: fx.cryptoMarketMap },
      "GET /api/crypto/bars": {
        body: {
          ...fx.cryptoBarsBtc,
          source: "live",
          warning: null,
        },
      },
    });
    const barCalls = () =>
      apiMock.filter((c) => c.url.pathname === "/api/crypto/bars");

    const { unmount } = renderAt(<CryptoBarsChartCard />, "/crypto");

    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });
    expect(barCalls()).toHaveLength(1);
    const stream = FakeEventSource.instances[0];
    expect(stream?.closed).toBe(false);

    unmount();
    expect(stream?.closed).toBe(true);

    await act(async () => {
      await vi.advanceTimersByTimeAsync(60_000);
    });
    expect(barCalls()).toHaveLength(1);
  });

  it("renders MarketMap strip and warning when live request falls back to stored bars", async () => {
    vi.useFakeTimers();

    mockApi({
      "GET /api/crypto/bars": {
        body: {
          ...fx.cryptoBarsBtc,
          source: "stored",
          warning: "Live Gate.io feed unavailable; showing stored bars.",
        },
      },
      "GET /api/crypto/market-map": {
        body: {
          ...fx.cryptoMarketMap,
          symbol: "BTCUSDT",
          timeframe: "H4",
          source: "stored",
          warning: "Live Gate.io feed unavailable (timeout); showing stored bars.",
        },
      },
    });

    renderAt(<CryptoBarsChartCard />, "/crypto");

    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });

    expect(screen.getByTestId("crypto-market-map-strip")).toBeInTheDocument();
    expect(
      screen.getByText(/Live Gate\.io feed unavailable \(timeout\); showing stored bars\./),
    ).toBeInTheDocument();
  });
});
