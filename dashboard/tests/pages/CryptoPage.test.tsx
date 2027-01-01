import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeAll, beforeEach, describe, expect, it } from "vitest";
import { App } from "@/App";
import { drawn, resetDrawn } from "@tests/support/chartStub";
import * as fx from "@tests/support/fixtures";
import { mockApi, renderAt, withSession } from "@tests/support/mockApi";
import { preloadPages } from "@tests/support/preloadPages";
import { baseRoutes } from "@tests/support/routes";

beforeAll(async () => {
  await preloadPages();
}, 60_000);

beforeEach(() => {
  resetDrawn();
});

function cryptoRoutes(overrides: Record<string, unknown> = {}) {
  return baseRoutes({
    "GET /api/crypto/status": { body: fx.cryptoStatus },
    "GET /api/crypto/funding": (call: { url: URL }) => {
      const sym = call.url.searchParams.get("symbol") ?? "BTCUSDT";
      return {
        body: sym === "ETHUSDT" ? fx.cryptoFundingEth : fx.cryptoFundingBtc,
      };
    },
    "GET /api/crypto/bars": (call: { url: URL }) => {
      const sym = call.url.searchParams.get("symbol") ?? "BTCUSDT";
      const tf = call.url.searchParams.get("timeframe") ?? "H4";
      const source =
        call.url.searchParams.get("source") === "stored" ? "stored" : "live";
      if (sym === "ETHUSDT") {
        return {
          body: { ...fx.cryptoBarsEth, symbol: sym, timeframe: tf, source },
        };
      }
      return {
        body: { ...fx.cryptoBarsBtc, symbol: sym, timeframe: tf, source },
      };
    },
    "GET /api/crypto/journal": (call: { url: URL }) => {
      const outcome = call.url.searchParams.get("outcome");
      const sym = call.url.searchParams.get("symbol");
      const filtered = fx.cryptoJournal.items.filter(
        (item) =>
          (!outcome || item.outcome === outcome) &&
          (!sym || item.symbol === sym),
      );
      return { body: { count: filtered.length, items: filtered } };
    },
    "POST /api/crypto/fetch": {
      body: {
        id: "job-crypto-1",
        kind: "crypto_fetch",
        params: { symbol: "BTCUSDT", timeframe: "H4", days: 30 },
        status: "queued",
        progress: null,
        log: [],
        result: null,
        error: null,
        cancel_requested: false,
        created_at: "2024-01-05T00:00:00Z",
        started_at: null,
        finished_at: null,
      },
    },
    ...overrides,
  });
}

describe("CryptoPage", () => {
  it("renders supported crypto instruments, funding rates and starter strategies", async () => {
    mockApi(cryptoRoutes());
    renderAt(<App />, "/crypto");

    expect(await screen.findByRole("heading", { name: /Crypto/i })).toBeInTheDocument();
    expect(
      screen.getByText(/Gate\.io perpetual funding rates/i),
    ).toBeInTheDocument();

    // Instruments table
    const instrumentsCard = await screen.findByTestId("crypto-instruments");
    for (const sym of ["BTCUSDT", "ETHUSDT", "BTCUSDT_SPOT", "ETHUSDT_SPOT"]) {
      expect(within(instrumentsCard).getByText(sym)).toBeInTheDocument();
    }

    // Funding panel stats & table
    const fundingPanel = await screen.findByTestId("crypto-funding-panel");
    expect((await within(fundingPanel).findAllByText(/0\.0100%/)).length).toBeGreaterThan(0);
    expect(within(fundingPanel).getAllByText(/10\.95%/).length).toBeGreaterThan(0);
    expect(within(fundingPanel).getByText(/9\.85%/)).toBeInTheDocument();

    // Starter strategies
    const strategiesCard = await screen.findByTestId("crypto-strategies");
    expect(within(strategiesCard).getByText("crypto_trend_4h")).toBeInTheDocument();
    expect(within(strategiesCard).getByText("crypto_range_1h")).toBeInTheDocument();
    expect(within(strategiesCard).getByText("H4")).toBeInTheDocument();
    expect(within(strategiesCard).getByText("H1")).toBeInTheDocument();
    expect(within(strategiesCard).getAllByText("Valid").length).toBe(2);
  });

  it("shows the strategy scorecard below the autopilot card", async () => {
    mockApi(cryptoRoutes({ "GET /api/crypto/scorecard": { body: fx.cryptoScorecard } }));
    renderAt(<App />, "/crypto");
    const scorecard = await screen.findByTestId("scorecard-card");
    expect(await within(scorecard).findByTestId("scorecard-row-testnet-crypto_trend_4h")).toBeInTheDocument();
    const autopilot = await screen.findByTestId("crypto-autopilot-card");
    expect(autopilot.compareDocumentPosition(scorecard) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it("shows the auto-pause card below the scorecard and refreshes the scorecard after a resume", async () => {
    const calls = mockApi(
      cryptoRoutes({
        ...withSession,
        "GET /api/crypto/scorecard": { body: fx.cryptoScorecard },
        "POST /api/crypto/strategies/spot_paper/crypto_meanrev_4h/resume": {
          body: { desk: "spot_paper", strategy: "crypto_meanrev_4h", paused: false, resumed_at: "2024-02-02T00:00:00Z", resume_reason: "ok" },
        },
      }),
    );
    const user = userEvent.setup();
    renderAt(<App />, "/crypto");
    const scorecard = await screen.findByTestId("scorecard-card");
    const pause = await screen.findByTestId("auto-pause-card");
    expect(scorecard.compareDocumentPosition(pause) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    const scorecardLoads = () =>
      calls.filter((c) => c.method === "GET" && c.url.pathname === "/api/crypto/scorecard").length;
    await within(scorecard).findByTestId("scorecard-row-testnet-crypto_trend_4h");
    const before = scorecardLoads();
    const resume = await within(pause).findByRole("button", { name: /resume/i });
    await waitFor(() => {
      expect(resume).toBeEnabled();
    });
    await user.click(resume);
    const dialog = await screen.findByRole("dialog");
    await user.type(within(dialog).getByLabelText(/type RESUME/i), "RESUME");
    await user.type(within(dialog).getByLabelText(/reason/i), "ok");
    await user.click(within(dialog).getByRole("button", { name: /confirm resume/i }));
    await waitFor(() => {
      expect(scorecardLoads()).toBeGreaterThan(before);
    });
  });

  it("shows the blocked-trades card below the strategy scorecard", async () => {
    mockApi(
      cryptoRoutes({
        "GET /api/crypto/scorecard": { body: fx.cryptoScorecard },
        "GET /api/crypto/shadow/summary": { body: fx.shadowSummary },
      }),
    );
    renderAt(<App />, "/crypto");
    const shadow = await screen.findByTestId("shadow-card");
    expect(await within(shadow).findByTestId("shadow-reason-fee_gate")).toBeInTheDocument();
    const scorecard = await screen.findByTestId("scorecard-card");
    expect(scorecard.compareDocumentPosition(shadow) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it("switches funding symbol from BTCUSDT to ETHUSDT", async () => {
    const user = userEvent.setup();
    const calls = mockApi(cryptoRoutes());
    renderAt(<App />, "/crypto");

    const fundingPanel = await screen.findByTestId("crypto-funding-panel");
    await within(fundingPanel).findAllByText(/10\.95%/);

    await user.click(within(fundingPanel).getByText("ETHUSDT"));

    await waitFor(() => {
      expect(
        calls.some(
          (c) =>
            c.method === "GET" &&
            c.url.pathname === "/api/crypto/funding" &&
            c.url.searchParams.get("symbol") === "ETHUSDT",
        ),
      ).toBe(true);
    });
    expect((await within(fundingPanel).findAllByText(/5\.48%|5\.475%/)).length).toBeGreaterThan(0);
  });

  it("posts to /api/crypto/fetch when Fetch Gate.io data is clicked", async () => {
    const user = userEvent.setup();
    const calls = mockApi(cryptoRoutes());
    renderAt(<App />, "/crypto");

    const fetchBtn = await screen.findByRole("button", { name: /Fetch Gate\.io data/i });
    await user.click(fetchBtn);

    await waitFor(() => {
      const fetchCall = calls.find(
        (c) => c.method === "POST" && c.url.pathname === "/api/crypto/fetch",
      );
      expect(fetchCall).toBeDefined();
      expect(fetchCall?.body).toEqual({
        symbol: "BTCUSDT",
        timeframe: "H4",
        days: 30,
        include_spot: true,
      });
    });
  });

  it("renders empty funding state, invalid strategy errors, and fetch error alert gracefully", async () => {
    const user = userEvent.setup();
    mockApi(
      cryptoRoutes({
        "GET /api/crypto/status": {
          body: {
            ...fx.cryptoStatus,
            strategies: [
              {
                ok: false,
                errors: ["missing required field: timeframe"],
                name: "broken_crypto",
                pairs: [],
                timeframe: null,
                direction: null,
                tunable_count: 0,
                source: "",
                path: "crypto/broken_crypto.yaml",
              },
            ],
          },
        },
        "GET /api/crypto/funding": {
          body: {
            symbol: "BTCUSDT",
            count: 0,
            latest_rate_pct: null,
            latest_annualized_pct: null,
            avg_annualized_pct: null,
            items: [],
          },
        },
        "POST /api/crypto/fetch": {
          status: 500,
          body: { detail: "Gate.io upstream unavailable" },
        },
      }),
    );
    renderAt(<App />, "/crypto");

    const fundingPanel = await screen.findByTestId("crypto-funding-panel");
    expect(
      await within(fundingPanel).findByText(
        /No funding history stored for BTCUSDT yet\. Click Fetch Gate\.io data above to download it\./i,
      ),
    ).toBeInTheDocument();

    const strategiesCard = await screen.findByTestId("crypto-strategies");
    expect(within(strategiesCard).getByText("broken_crypto")).toBeInTheDocument();
    expect(within(strategiesCard).getByText("Invalid")).toBeInTheDocument();
    expect(
      within(strategiesCard).getByText(/missing required field: timeframe/i),
    ).toBeInTheDocument();

    await user.click(within(fundingPanel).getByRole("button", { name: /Fetch Gate\.io data/i }));
    expect(await within(fundingPanel).findByRole("alert")).toHaveTextContent(
      /Gate\.io upstream unavailable/i,
    );
  });

  it("renders crypto risk policy summary and fail-closed policy error alert", async () => {
    mockApi(cryptoRoutes());
    renderAt(<App />, "/crypto");

    const riskCard = await screen.findByTestId("crypto-risk-preflight-card");
    expect(within(riskCard).getByText(/0\.5%/)).toBeInTheDocument();
    expect(within(riskCard).getByText(/1\.0%/)).toBeInTheDocument();
    expect(within(riskCard).getByText(/1×/)).toBeInTheDocument();
    expect(within(riskCard).getByText(/2×/)).toBeInTheDocument();
    expect(within(riskCard).getByText(/3% \/ 6% \/ 15%/)).toBeInTheDocument();
    expect(within(riskCard).getByText(/1\.5%/)).toBeInTheDocument();
    expect(within(riskCard).getByText(/BTCUSDT_SPOT/)).toBeInTheDocument();
  });

  it("renders red fail-closed alert when crypto risk policy has an error", async () => {
    mockApi(
      cryptoRoutes({
        "GET /api/crypto/status": {
          body: {
            ...fx.cryptoStatus,
            policy: null,
            policy_error: "crypto_risk.yaml missing max_leverage",
          },
        },
      }),
    );
    renderAt(<App />, "/crypto");

    const riskCard = await screen.findByTestId("crypto-risk-preflight-card");
    const alert = within(riskCard).getByRole("alert");
    expect(alert).toHaveTextContent(/Crypto risk policy error/i);
    expect(alert).toHaveTextContent(/crypto_risk\.yaml missing max_leverage/i);
  });

  it("runs testnet preflight and renders passing and failing check badges", async () => {
    const user = userEvent.setup();
    const calls = mockApi(
      cryptoRoutes({
        "POST /api/crypto/preflight": { body: fx.cryptoPreflightPass },
      }),
    );
    renderAt(<App />, "/crypto");

    const riskCard = await screen.findByTestId("crypto-risk-preflight-card");
    await user.click(within(riskCard).getByRole("button", { name: /Run Testnet Preflight/i }));

    await waitFor(() => {
      expect(
        calls.some((c) => c.method === "POST" && c.url.pathname === "/api/crypto/preflight"),
      ).toBe(true);
    });

    expect(await within(riskCard).findByText(/api_key_permissions/i)).toBeInTheDocument();
    expect(
      within(riskCard).getByText(
        /Gate\.io testnet API key verified trade-only with zero withdrawal permissions\./i,
      ),
    ).toBeInTheDocument();
    expect(within(riskCard).getByText(/trade-only verified/i)).toBeInTheDocument();
    expect(within(riskCard).getAllByText(/^Pass$/i).length).toBe(3);

    // Now test failing preflight
    mockApi(
      cryptoRoutes({
        "POST /api/crypto/preflight": { body: fx.cryptoPreflightFail },
      }),
    );
    await user.click(within(riskCard).getByRole("button", { name: /Run Testnet Preflight/i }));

    expect(
      (await within(riskCard).findAllByText(/API key has withdrawal permission enabled/i)).length,
    ).toBeGreaterThan(0);
    expect(within(riskCard).getAllByText(/^Fail$/i).length).toBe(1);
  });

  it("runs crypto backtest (Strategies A & C) and renders metrics and benchmark badge", async () => {
    const user = userEvent.setup();
    const calls = mockApi(
      cryptoRoutes({
        "POST /api/crypto/backtest": {
          body: {
            id: "job-crypto-bt-1",
            kind: "crypto_backtest",
            params: { spec: "crypto/crypto_trend_4h.yaml", symbol: "BTCUSDT" },
            status: "done",
            progress: 1.0,
            log: [],
            result: fx.cryptoBacktestResult,
            error: null,
            cancel_requested: false,
            created_at: "2024-01-05T00:00:00Z",
            started_at: "2024-01-05T00:00:01Z",
            finished_at: "2024-01-05T00:00:02Z",
          },
        },
      }),
    );
    renderAt(<App />, "/crypto");

    const btCard = await screen.findByTestId("crypto-backtest-card");
    await user.click(within(btCard).getByRole("button", { name: /Run Crypto Backtest/i }));

    await waitFor(() => {
      const btCall = calls.find(
        (c) => c.method === "POST" && c.url.pathname === "/api/crypto/backtest",
      );
      expect(btCall).toBeDefined();
      expect(btCall?.body).toMatchObject({
        spec: "crypto/crypto_trend_4h.yaml",
        symbol: "BTCUSDT",
      });
    });

    expect(await within(btCard).findByText(/Beats BTC Buy-and-Hold/i)).toBeInTheDocument();
    expect(within(btCard).getByText(/\+14\.21%/)).toBeInTheDocument();
    expect(within(btCard).getByText(/1\.85/)).toBeInTheDocument();
    expect(within(btCard).getByText(/55\.6%/)).toBeInTheDocument();
    expect(within(btCard).getByText(/\+9\.50%/)).toBeInTheDocument();
  });

  it("switches to Strategy B tab, runs funding capture, and renders funding collected + benchmark", async () => {
    const user = userEvent.setup();
    const calls = mockApi(
      cryptoRoutes({
        "POST /api/crypto/funding-capture": {
          body: {
            id: "job-crypto-fc-1",
            kind: "crypto_funding_capture",
            params: { perp_symbol: "BTCUSDT", timeframe: "H4" },
            status: "done",
            progress: 1.0,
            log: [],
            result: fx.cryptoFundingCaptureResult,
            error: null,
            cancel_requested: false,
            created_at: "2024-01-05T00:00:00Z",
            started_at: "2024-01-05T00:00:01Z",
            finished_at: "2024-01-05T00:00:02Z",
          },
        },
      }),
    );
    renderAt(<App />, "/crypto");

    const btCard = await screen.findByTestId("crypto-backtest-card");
    await user.click(within(btCard).getByRole("tab", { name: /Strategy B/i }));
    await user.click(within(btCard).getByRole("button", { name: /Run Strategy B/i }));

    await waitFor(() => {
      const fcCall = calls.find(
        (c) => c.method === "POST" && c.url.pathname === "/api/crypto/funding-capture",
      );
      expect(fcCall).toBeDefined();
      expect(fcCall?.body).toMatchObject({
        perp_symbol: "BTCUSDT",
        timeframe: "H4",
      });
    });

    expect(await within(btCard).findByText(/Beats BTC Buy-and-Hold/i)).toBeInTheDocument();
    expect(within(btCard).getByText(/\$640\.00/)).toBeInTheDocument();
    expect(within(btCard).getByText(/\+6\.15%/)).toBeInTheDocument();
    expect(within(btCard).getByText(/\+4\.20%/)).toBeInTheDocument();
  });

  it("shows a clean error alert when a crypto backtest job fails", async () => {
    const user = userEvent.setup();
    mockApi(
      cryptoRoutes({
        "POST /api/crypto/backtest": {
          body: {
            id: "job-crypto-bt-fail",
            kind: "crypto_backtest",
            params: { spec: "crypto/crypto_trend_4h.yaml", symbol: "BTCUSDT" },
            status: "failed",
            progress: null,
            log: [],
            result: null,
            error: "No stored bars for BTCUSDT H4 — open Crypto → Fetch Gate.io data first.",
            cancel_requested: false,
            created_at: "2024-01-05T00:00:00Z",
            started_at: "2024-01-05T00:00:01Z",
            finished_at: "2024-01-05T00:00:02Z",
          },
        },
      }),
    );
    renderAt(<App />, "/crypto");

    const btCard = await screen.findByTestId("crypto-backtest-card");
    await user.click(within(btCard).getByRole("button", { name: /Run Crypto Backtest/i }));

    expect(await within(btCard).findByRole("alert")).toHaveTextContent(
      /No stored bars for BTCUSDT H4/i,
    );
  });

  it("polls crypto backtest job from queued -> running -> done and renders metrics", async () => {
    const user = userEvent.setup();
    const baseJob = {
      id: "job-crypto-bt-poll",
      kind: "crypto_backtest",
      params: { spec: "crypto/crypto_trend_4h.yaml", symbol: "BTCUSDT" },
      progress: null as number | null,
      log: [] as string[],
      result: null as unknown,
      error: null as string | null,
      cancel_requested: false,
      created_at: "2024-01-05T00:00:00Z",
      started_at: null as string | null,
      finished_at: null as string | null,
    };

    let pollCount = 0;
    const calls = mockApi(
      cryptoRoutes({
        "POST /api/crypto/backtest": {
          body: { ...baseJob, status: "queued" },
        },
        "GET /api/jobs": () => {
          pollCount += 1;
          if (pollCount === 1) {
            return {
              body: [
                {
                  ...baseJob,
                  status: "running",
                  progress: 0.4,
                  started_at: "2024-01-05T00:00:01Z",
                },
              ],
            };
          }
          return {
            body: [
              {
                ...baseJob,
                status: "done",
                progress: 1.0,
                started_at: "2024-01-05T00:00:01Z",
                finished_at: "2024-01-05T00:00:02Z",
                result: fx.cryptoBacktestResult,
              },
            ],
          };
        },
      }),
    );

    renderAt(<App />, "/crypto");
    const btCard = await screen.findByTestId("crypto-backtest-card");
    await user.click(within(btCard).getByRole("button", { name: /Run Crypto Backtest/i }));

    expect(
      await within(btCard).findByText(/Beats BTC Buy-and-Hold/i, {}, { timeout: 5_000 }),
    ).toBeInTheDocument();
    expect(within(btCard).getByText(/\+14\.21%/)).toBeInTheDocument();
    expect(within(btCard).getByText(/1\.85/)).toBeInTheDocument();
    expect(pollCount).toBeGreaterThanOrEqual(2);
    expect(
      calls.filter((c) => c.method === "GET" && c.url.pathname === "/api/jobs").length,
    ).toBeGreaterThanOrEqual(2);
  });

  it("polls crypto backtest job from queued -> running -> failed and displays error alert", async () => {
    const user = userEvent.setup();
    const baseJob = {
      id: "job-crypto-bt-poll-fail",
      kind: "crypto_backtest",
      params: { spec: "crypto/crypto_trend_4h.yaml", symbol: "BTCUSDT" },
      progress: null as number | null,
      log: [] as string[],
      result: null as unknown,
      error: null as string | null,
      cancel_requested: false,
      created_at: "2024-01-05T00:00:00Z",
      started_at: null as string | null,
      finished_at: null as string | null,
    };

    let pollCount = 0;
    mockApi(
      cryptoRoutes({
        "POST /api/crypto/backtest": {
          body: { ...baseJob, status: "queued" },
        },
        "GET /api/jobs": () => {
          pollCount += 1;
          if (pollCount === 1) {
            return {
              body: [{ ...baseJob, status: "running", progress: 0.2 }],
            };
          }
          return {
            body: [
              {
                ...baseJob,
                status: "failed",
                finished_at: "2024-01-05T00:00:02Z",
                error: "Insufficient bars for SMA200 warmup",
              },
            ],
          };
        },
      }),
    );

    renderAt(<App />, "/crypto");
    const btCard = await screen.findByTestId("crypto-backtest-card");
    await user.click(within(btCard).getByRole("button", { name: /Run Crypto Backtest/i }));

    const alert = await within(btCard).findByRole("alert", {}, { timeout: 5_000 });
    expect(alert).toHaveTextContent(/Insufficient bars for SMA200 warmup/i);
    expect(within(btCard).queryByTestId("crypto-backtest-result")).not.toBeInTheDocument();
    expect(pollCount).toBeGreaterThanOrEqual(2);
  });

  it("loads live crypto candles by default with LIVE badge and switches symbol and timeframe", async () => {
    const user = userEvent.setup();
    const calls = mockApi(cryptoRoutes());
    renderAt(<App />, "/crypto");

    const chartCard = await screen.findByTestId("crypto-bars-chart-card");
    expect(await within(chartCard).findByText("BTCUSDT · H4")).toBeInTheDocument();
    expect(
      within(chartCard).getByText(
        /Live Gate\.io candles and real-time SSE tick stream for perpetual and spot pairs\./i,
      ),
    ).toBeInTheDocument();
    expect(within(chartCard).getByText("Connecting…")).toBeInTheDocument();
    expect(within(chartCard).getByText(/3 bars/)).toBeInTheDocument();
    expect(within(chartCard).getByText(/5 Jan 00:00 UTC/)).toBeInTheDocument();
    expect(
      within(chartCard).getByRole("img", { name: "BTCUSDT H4 candlestick chart" }),
    ).toBeInTheDocument();
    expect(drawn.series.some((s) => s.kind === "candlestick" && s.data.length === 3)).toBe(true);
    expect(
      calls.some(
        (c) =>
          c.method === "GET" &&
          c.url.pathname === "/api/crypto/bars" &&
          c.url.searchParams.get("symbol") === "BTCUSDT" &&
          c.url.searchParams.get("timeframe") === "H4" &&
          c.url.searchParams.get("source") === "live",
      ),
    ).toBe(true);

    await user.click(within(chartCard).getByText("ETHUSDT"));
    await user.click(within(chartCard).getByText("H1"));

    await waitFor(() => {
      expect(
        calls.some(
          (c) =>
            c.method === "GET" &&
            c.url.pathname === "/api/crypto/bars" &&
            c.url.searchParams.get("symbol") === "ETHUSDT" &&
            c.url.searchParams.get("timeframe") === "H1" &&
            c.url.searchParams.get("source") === "live",
        ),
      ).toBe(true);
    });

    expect(await within(chartCard).findByText("ETHUSDT · H1")).toBeInTheDocument();
    expect(within(chartCard).getByText(/2 bars/)).toBeInTheDocument();
    expect(
      within(chartCard).getByRole("img", { name: "ETHUSDT H1 candlestick chart" }),
    ).toBeInTheDocument();
  });

  it("loads live M15 candles immediately when M15 timeframe is selected", async () => {
    const user = userEvent.setup();
    const calls = mockApi(cryptoRoutes());
    renderAt(<App />, "/crypto");

    const chartCard = await screen.findByTestId("crypto-bars-chart-card");
    await within(chartCard).findByText("BTCUSDT · H4");

    await user.click(within(chartCard).getByText("M15"));

    await waitFor(() => {
      expect(
        calls.some(
          (c) =>
            c.method === "GET" &&
            c.url.pathname === "/api/crypto/bars" &&
            c.url.searchParams.get("symbol") === "BTCUSDT" &&
            c.url.searchParams.get("timeframe") === "M15" &&
            c.url.searchParams.get("source") === "live",
        ),
      ).toBe(true);
    });

    expect(await within(chartCard).findByText("BTCUSDT · M15")).toBeInTheDocument();
    expect(within(chartCard).getByText("Connecting…")).toBeInTheDocument();
    expect(
      within(chartCard).getByRole("img", { name: "BTCUSDT M15 candlestick chart" }),
    ).toBeInTheDocument();
  });

  it("switches to Stored mode with STORED badge, empty download hint, and reload after Gate.io fetch", async () => {
    const user = userEvent.setup();
    let submitted = false;
    let fetched = false;
    const calls = mockApi(
      cryptoRoutes({
        "GET /api/crypto/bars": (call: { url: URL }) => {
          const source =
            call.url.searchParams.get("source") === "stored" ? "stored" : "live";
          if (source === "stored" && !fetched) {
            return {
              body: {
                symbol: "BTCUSDT",
                timeframe: "H4",
                digits: 2,
                count: 0,
                source: "stored",
                warning: null,
                bars: [],
              },
            };
          }
          return { body: { ...fx.cryptoBarsBtc, source } };
        },
        "POST /api/crypto/fetch": () => {
          submitted = true;
          return {
            body: {
              id: "job-crypto-reload",
              kind: "crypto_fetch",
              params: { symbol: "BTCUSDT", timeframe: "H4", days: 30 },
              status: "queued",
              progress: null,
              log: [],
              result: null,
              error: null,
              cancel_requested: false,
              created_at: "2024-01-05T00:00:00Z",
              started_at: null,
              finished_at: null,
            },
          };
        },
        "GET /api/jobs": () => {
          if (!submitted) return { body: [] };
          fetched = true;
          return {
            body: [
              {
                id: "job-crypto-reload",
                kind: "crypto_fetch",
                params: { symbol: "BTCUSDT", timeframe: "H4", days: 30 },
                status: "done",
                progress: 1,
                log: [],
                result: {
                  kind: "crypto_fetch",
                  symbol: "BTCUSDT",
                  timeframe: "H4",
                  bars_fetched: 3,
                  funding_fetched: 3,
                  start: "2024-01-01T00:00:00Z",
                  end: "2024-01-05T00:00:00Z",
                },
                error: null,
                cancel_requested: false,
                created_at: "2024-01-05T00:00:00Z",
                started_at: "2024-01-05T00:00:01Z",
                finished_at: "2024-01-05T00:00:02Z",
              },
            ],
          };
        },
      }),
    );
    renderAt(<App />, "/crypto");

    const chartCard = await screen.findByTestId("crypto-bars-chart-card");
    await within(chartCard).findByText("Connecting…");

    await user.click(within(chartCard).getByText("Stored"));

    await waitFor(() => {
      expect(
        calls.some(
          (c) =>
            c.method === "GET" &&
            c.url.pathname === "/api/crypto/bars" &&
            c.url.searchParams.get("source") === "stored",
        ),
      ).toBe(true);
    });

    expect(
      within(chartCard).getByText(
        /Stored local Gate\.io OHLCV bars used for backtesting\./i,
      ),
    ).toBeInTheDocument();
    expect(
      await within(chartCard).findByText(
        /Fetch Gate\.io data below to download BTCUSDT H4 bars\./i,
      ),
    ).toBeInTheDocument();

    const fundingPanel = await screen.findByTestId("crypto-funding-panel");
    await user.click(within(fundingPanel).getByRole("button", { name: /Fetch Gate\.io data/i }));

    expect(await within(chartCard).findByText("BTCUSDT · H4")).toBeInTheDocument();
    expect(within(chartCard).getByText("STORED")).toBeInTheDocument();
    expect(within(chartCard).getByText(/3 bars/)).toBeInTheDocument();
    expect(
      calls.filter(
        (c) =>
          c.method === "GET" &&
          c.url.pathname === "/api/crypto/bars" &&
          c.url.searchParams.get("source") === "stored",
      ).length,
    ).toBeGreaterThanOrEqual(2);
  });

  it("displays empty live state, warning banner, and triggers reload when Refresh is clicked", async () => {
    const user = userEvent.setup();
    let modeResponse: "empty" | "warning" = "empty";
    const calls = mockApi(
      cryptoRoutes({
        "GET /api/crypto/bars": () => {
          if (modeResponse === "empty") {
            return {
              body: {
                symbol: "BTCUSDT",
                timeframe: "H4",
                digits: 2,
                count: 0,
                source: "live",
                warning: null,
                bars: [],
              },
            };
          }
          return {
            body: {
              ...fx.cryptoBarsBtc,
              source: "stored",
              warning: "Gate.io live feed unavailable; showing stored bars.",
            },
          };
        },
      }),
    );
    renderAt(<App />, "/crypto");

    const chartCard = await screen.findByTestId("crypto-bars-chart-card");
    expect(
      await within(chartCard).findByText(
        /No live bars returned for BTCUSDT H4/i,
      ),
    ).toBeInTheDocument();

    modeResponse = "warning";
    const initialCalls = calls.filter(
      (c) => c.method === "GET" && c.url.pathname === "/api/crypto/bars",
    ).length;

    await user.click(
      within(chartCard).getByRole("button", { name: /Refresh chart/i }),
    );

    await waitFor(() => {
      expect(
        calls.filter(
          (c) => c.method === "GET" && c.url.pathname === "/api/crypto/bars",
        ).length,
      ).toBeGreaterThan(initialCalls);
    });

    const warningAlert = await within(chartCard).findByRole("status");
    expect(warningAlert).toHaveTextContent(
      /Gate\.io live feed unavailable; showing stored bars\./i,
    );
    expect(within(chartCard).getByText("STORED")).toBeInTheDocument();
  });

  it("renders crypto journal entries including emergency_closed with KILL badge and reasons", async () => {
    mockApi(cryptoRoutes());
    renderAt(<App />, "/crypto");

    const journalCard = await screen.findByTestId("crypto-journal-card");
    expect(await within(journalCard).findByText("5 Jan 00:00 UTC")).toBeInTheDocument();
    expect(within(journalCard).getAllByText("crypto_trend_4h").length).toBe(2);
    expect(within(journalCard).getByText("crypto_range_1h")).toBeInTheDocument();
    expect(within(journalCard).getAllByText("BUY").length).toBe(2);
    expect(within(journalCard).getByText("SELL")).toBeInTheDocument();
    expect(within(journalCard).getByText("0.025")).toBeInTheDocument();
    expect(within(journalCard).getByText("64000.00 / 62500.00")).toBeInTheDocument();
    expect(within(journalCard).getByText("within crypto risk limits")).toBeInTheDocument();
    expect(
      within(journalCard).getByText("stop-loss verification failed — position closed"),
    ).toBeInTheDocument();
    expect(within(journalCard).getByText("KILL")).toBeInTheDocument();
    expect(within(journalCard).getByText(/Price above 200 EMA/i)).toBeInTheDocument();
    expect(within(journalCard).getByText(/Exchange stop placement timed out/i)).toBeInTheDocument();
  });

  it("filters crypto journal by outcome and symbol and renders empty states", async () => {
    const user = userEvent.setup();
    const calls = mockApi(cryptoRoutes());
    renderAt(<App />, "/crypto");

    const journalCard = await screen.findByTestId("crypto-journal-card");
    await within(journalCard).findByText("within crypto risk limits");

    // Switch outcome filter to rejected
    await user.click(within(journalCard).getByRole("radio", { name: "rejected" }));

    await waitFor(() => {
      expect(
        calls.some(
          (c) =>
            c.method === "GET" &&
            c.url.pathname === "/api/crypto/journal" &&
            c.url.searchParams.get("outcome") === "rejected",
        ),
      ).toBe(true);
    });

    expect(await within(journalCard).findByText("daily loss limit reached")).toBeInTheDocument();
    expect(
      within(journalCard).queryByText("within crypto risk limits"),
    ).not.toBeInTheDocument();

    // Filter further by BTCUSDT -> no matching decisions
    await user.click(within(journalCard).getByRole("radio", { name: "BTCUSDT" }));
    expect(
      await within(journalCard).findByText(/No matching crypto decisions\./i),
    ).toBeInTheDocument();
  });

  it("renders empty crypto journal state when no decisions are recorded", async () => {
    mockApi(
      cryptoRoutes({
        "GET /api/crypto/journal": { body: { count: 0, items: [] } },
      }),
    );
    renderAt(<App />, "/crypto");

    const journalCard = await screen.findByTestId("crypto-journal-card");
    expect(
      await within(journalCard).findByText(/No crypto decisions recorded yet\./i),
    ).toBeInTheDocument();
  });

  it("renders Gate.io testnet account balances, open positions with verified/missing stop-loss badges, and reloads on Refresh", async () => {
    const user = userEvent.setup();
    const calls = mockApi(cryptoRoutes());
    renderAt(<App />, "/crypto");

    const accountCard = await screen.findByTestId("crypto-account-card");
    expect(
      within(accountCard).getByText(/Gate\.io testnet account & positions/i),
    ).toBeInTheDocument();
    expect(await within(accountCard).findByText("10245.50 USDT")).toBeInTheDocument();
    expect(within(accountCard).getByText("8500.00 USDT")).toBeInTheDocument();
    expect(within(accountCard).getByText("10100.00 USDT")).toBeInTheDocument();
    expect(within(accountCard).getByText(/145\.50 USDT/)).toBeInTheDocument();
    expect(within(accountCard).getByText(/1600\.00 USDT/)).toBeInTheDocument();
    expect(within(accountCard).getByText("TESTNET")).toBeInTheDocument();

    // Open positions table with verified & missing stop-loss badges
    expect(within(accountCard).getByText("BTCUSDT")).toBeInTheDocument();
    expect(within(accountCard).getByText("64000.00")).toBeInTheDocument();
    expect(within(accountCard).getByText("62500.00")).toBeInTheDocument();
    expect(within(accountCard).getByText("Verified")).toBeInTheDocument();

    expect(within(accountCard).getByText("ETHUSDT")).toBeInTheDocument();
    expect(within(accountCard).getByText("3200.00")).toBeInTheDocument();
    expect(within(accountCard).getByText("Missing")).toBeInTheDocument();

    const initialAccountCalls = calls.filter(
      (c) => c.method === "GET" && c.url.pathname === "/api/crypto/account",
    ).length;
    await user.click(within(accountCard).getByRole("button", { name: /Refresh/i }));

    await waitFor(() => {
      expect(
        calls.filter(
          (c) => c.method === "GET" && c.url.pathname === "/api/crypto/account",
        ).length,
      ).toBeGreaterThan(initialAccountCalls);
    });
  });

  it("renders unconfigured/disconnected account alert, dual-mode warning, and empty open positions", async () => {
    mockApi(
      cryptoRoutes({
        "GET /api/crypto/account": { body: fx.cryptoAccountDisconnected },
      }),
    );
    const { unmount } = renderAt(<App />, "/crypto");

    const accountCard = await screen.findByTestId("crypto-account-card");
    const alert = await within(accountCard).findByRole("alert");
    expect(alert).toHaveTextContent(
      /Gate\.io testnet API credentials not set in \.env\./i,
    );
    unmount();

    mockApi(
      cryptoRoutes({
        "GET /api/crypto/account": {
          body: {
            ...fx.cryptoAccountEmpty,
            in_dual_mode: true,
          },
        },
      }),
    );
    renderAt(<App />, "/crypto");

    const dualCard = await screen.findByTestId("crypto-account-card");
    expect(await within(dualCard).findByRole("alert")).toHaveTextContent(
      /dual|hedge|single-position/i,
    );
    expect(
      within(dualCard).getByText(/No open Gate\.io testnet positions\./i),
    ).toBeInTheDocument();
  });

  it("runs a dry-run crypto cycle, polls queued -> running -> done, shows result, and reloads account and journal", async () => {
    const user = userEvent.setup();
    const baseJob = {
      id: "job-crypto-step-1",
      kind: "crypto_run_step",
      params: {
        spec: "crypto/crypto_trend_4h.yaml",
        symbol: "BTCUSDT",
        execution_mode: "dry_run",
        bars_source: "live",
      },
      progress: null as number | null,
      log: [] as string[],
      result: null as unknown,
      error: null as string | null,
      cancel_requested: false,
      created_at: "2024-01-05T00:00:00Z",
      started_at: null as string | null,
      finished_at: null as string | null,
    };

    let submitted = false;
    let pollCount = 0;
    const calls = mockApi(
      cryptoRoutes({
        "POST /api/crypto/run-step": () => {
          submitted = true;
          return { body: { ...baseJob, status: "queued" } };
        },
        "GET /api/jobs": () => {
          if (!submitted) return { body: [] };
          pollCount += 1;
          if (pollCount === 1) {
            return {
              body: [{ ...baseJob, status: "running", progress: 0.5 }],
            };
          }
          return {
            body: [
              {
                ...baseJob,
                status: "done",
                progress: 1.0,
                finished_at: "2024-01-05T00:00:02Z",
                result: fx.cryptoRunStepDryRunResult,
              },
            ],
          };
        },
      }),
    );

    renderAt(<App />, "/crypto");

    const stepCard = await screen.findByTestId("crypto-run-step-card");
    await screen.findByTestId("crypto-account-card");
    const journalCard = await screen.findByTestId("crypto-journal-card");
    await within(journalCard).findByText("within crypto risk limits");

    const accountCallsBefore = calls.filter(
      (c) => c.method === "GET" && c.url.pathname === "/api/crypto/account",
    ).length;
    const journalCallsBefore = calls.filter(
      (c) => c.method === "GET" && c.url.pathname === "/api/crypto/journal",
    ).length;

    await user.click(
      within(stepCard).getByRole("button", { name: /Run Crypto Cycle/i }),
    );

    await waitFor(() => {
      const postCall = calls.find(
        (c) => c.method === "POST" && c.url.pathname === "/api/crypto/run-step",
      );
      expect(postCall).toBeDefined();
      expect(postCall?.body).toEqual({
        spec: "crypto/crypto_trend_4h.yaml",
        symbol: "BTCUSDT",
        execution_mode: "dry_run",
        bars_source: "live",
      });
    });

    const resultPanel = await within(stepCard).findByTestId(
      "crypto-run-step-result",
      {},
      { timeout: 5_000 },
    );
    expect(within(resultPanel).getByText("DRY RUN")).toBeInTheDocument();
    expect(within(resultPanel).getByText("0.025")).toBeInTheDocument();
    expect(within(resultPanel).getByText(/64500\.00/)).toBeInTheDocument();
    expect(within(resultPanel).getByText(/63000\.00/)).toBeInTheDocument();
    expect(within(resultPanel).getByText(/5 Jan 00:00 UTC/)).toBeInTheDocument();
    expect(within(resultPanel).getByText(/10245\.50 USDT/)).toBeInTheDocument();
    expect(
      within(resultPanel).getByText(/within crypto risk limits/i),
    ).toBeInTheDocument();

    // Verify BOTH account and journal reloaded after cycle completion
    await waitFor(() => {
      expect(
        calls.filter(
          (c) => c.method === "GET" && c.url.pathname === "/api/crypto/account",
        ).length,
      ).toBeGreaterThan(accountCallsBefore);
      expect(
        calls.filter(
          (c) => c.method === "GET" && c.url.pathname === "/api/crypto/journal",
        ).length,
      ).toBeGreaterThan(journalCallsBefore);
    });
  });

  it("disables Run Crypto Cycle and shows kill-switch alert when effective_killed is true", async () => {
    mockApi(
      cryptoRoutes({
        "GET /api/crypto/status": {
          body: {
            ...fx.cryptoStatus,
            kill_switch: { engaged: true, reason: "manual crypto halt" },
            effective_killed: true,
          },
        },
      }),
    );
    renderAt(<App />, "/crypto");

    const stepCard = await screen.findByTestId("crypto-run-step-card");
    const runBtn = within(stepCard).getByRole("button", {
      name: /Run Crypto Cycle/i,
    });
    expect(runBtn).toBeDisabled();
    expect(within(stepCard).getByRole("alert")).toHaveTextContent(
      /Trading is halted by the crypto or global kill switch\. Clear it on Safety before running a cycle\./i,
    );
  });

  it("shows Testnet safety banner when switched to Testnet and handles failed cycle jobs cleanly", async () => {
    const user = userEvent.setup();
    const calls = mockApi(
      cryptoRoutes({
        "POST /api/crypto/run-step": {
          body: {
            id: "job-crypto-step-fail",
            kind: "crypto_run_step",
            params: {
              spec: "crypto/crypto_trend_4h.yaml",
              symbol: "BTCUSDT",
              execution_mode: "testnet",
              bars_source: "live",
            },
            status: "failed",
            progress: null,
            log: [],
            result: null,
            error: "Gate.io testnet order rejected: insufficient margin",
            cancel_requested: false,
            created_at: "2024-01-05T00:00:00Z",
            started_at: "2024-01-05T00:00:01Z",
            finished_at: "2024-01-05T00:00:02Z",
          },
        },
      }),
    );
    renderAt(<App />, "/crypto");

    const stepCard = await screen.findByTestId("crypto-run-step-card");
    await user.click(within(stepCard).getByText("Testnet"));

    expect(
      within(stepCard).getByText(
        /Testnet mode places real Gate\.io testnet orders with mandatory post-fill stop-loss verification\. Real money live mode is disabled\./i,
      ),
    ).toBeInTheDocument();

    await user.click(
      within(stepCard).getByRole("button", { name: /Run Crypto Cycle/i }),
    );

    await waitFor(() => {
      const postCall = calls.find(
        (c) => c.method === "POST" && c.url.pathname === "/api/crypto/run-step",
      );
      expect(postCall?.body).toMatchObject({ execution_mode: "testnet" });
    });

    expect(await within(stepCard).findByRole("alert")).toHaveTextContent(
      /Gate\.io testnet order rejected: insufficient margin/i,
    );
  });

  it("switches to Walk-Forward & Stress tab, runs validation, polls to done, and renders promotion gate, folds, Monte Carlo stats, and stress scenarios", async () => {
    const user = userEvent.setup();
    const baseJob = {
      id: "job-crypto-val-1",
      kind: "crypto_validate",
      params: {
        spec: "crypto/crypto_trend_4h.yaml",
        symbol: "BTCUSDT",
        n_folds: 3,
      },
      progress: null as number | null,
      log: [] as string[],
      result: null as unknown,
      error: null as string | null,
      cancel_requested: false,
      created_at: "2024-01-05T00:00:00Z",
      started_at: null as string | null,
      finished_at: null as string | null,
    };

    let submitted = false;
    let pollCount = 0;
    const calls = mockApi(
      cryptoRoutes({
        "POST /api/crypto/validate": () => {
          submitted = true;
          return { body: { ...baseJob, status: "queued" } };
        },
        "GET /api/jobs": () => {
          if (!submitted) return { body: [] };
          pollCount += 1;
          if (pollCount === 1) {
            return { body: [{ ...baseJob, status: "running", progress: 0.5 }] };
          }
          return {
            body: [
              {
                ...baseJob,
                status: "done",
                progress: 1,
                started_at: "2024-01-05T00:00:01Z",
                finished_at: "2024-01-05T00:00:02Z",
                result: fx.cryptoValidateResult,
              },
            ],
          };
        },
      }),
    );

    renderAt(<App />, "/crypto");

    const btCard = await screen.findByTestId("crypto-backtest-card");
    await user.click(
      within(btCard).getByRole("tab", { name: /Walk-Forward & Stress/i }),
    );
    await user.click(
      within(btCard).getByRole("button", { name: /Run Walk-Forward & Stress/i }),
    );

    await waitFor(() => {
      const valCall = calls.find(
        (c) => c.method === "POST" && c.url.pathname === "/api/crypto/validate",
      );
      expect(valCall).toBeDefined();
      expect(valCall?.body).toMatchObject({
        spec: "crypto/crypto_trend_4h.yaml",
        symbol: "BTCUSDT",
        n_folds: 3,
      });
    });

    const valResult = await within(btCard).findByTestId(
      "crypto-validate-result",
      {},
      { timeout: 5_000 },
    );

    // Look-ahead / warm-up checks
    const lookahead = within(valResult).getByTestId("check-lookahead");
    expect(lookahead).toHaveAttribute("data-color", "green");
    expect(within(valResult).getByTestId("check-warmup")).toHaveAttribute("data-color", "orange");

    // Promotion gate banner + gate reasons
    expect(
      within(valResult).getByText(/Promotion gate passed/i),
    ).toBeInTheDocument();
    expect(
      within(valResult).getByText(/OOS expectancy \+0\.42R >= 0\.00R/i),
    ).toBeInTheDocument();

    // Summary stats (OOS Return, Expectancy, Positive Folds, MC p05/p95, OOS Trades)
    expect(within(valResult).getAllByText("+18.40%").length).toBeGreaterThan(0);
    expect(within(valResult).getAllByText("+0.42R").length).toBeGreaterThan(0);
    expect(within(valResult).getByText("3/3")).toBeInTheDocument();
    expect(within(valResult).getByText("+0.12R")).toBeInTheDocument();
    expect(within(valResult).getByText("8.75%")).toBeInTheDocument();
    expect(within(valResult).getByText("34")).toBeInTheDocument();

    // Walk-Forward fold rows
    expect(within(valResult).getByText(/2024-01-01.*2024-02-01/)).toBeInTheDocument();
    expect(within(valResult).getByText(/2024-02-01.*2024-03-01/)).toBeInTheDocument();
    expect(within(valResult).getByText(/2024-03-01.*2024-04-01/)).toBeInTheDocument();

    // Stress scenario rows
    expect(within(valResult).getByText("Baseline costs")).toBeInTheDocument();
    expect(within(valResult).getByText("2x Fees & Slippage")).toBeInTheDocument();
    expect(
      within(valResult).getByText("3x Costs + 2x Adverse Funding"),
    ).toBeInTheDocument();
    expect(within(valResult).getAllByText("PASS").length).toBe(3);
    expect(pollCount).toBeGreaterThanOrEqual(2);
  });

  it("closes a single open testnet position after confirmation modal and reloads account", async () => {
    const user = userEvent.setup();
    const calls = mockApi(
      cryptoRoutes({
        "POST /api/crypto/positions/BTCUSDT/close": {
          body: {
            ok: true,
            symbol: "BTCUSDT",
            detail: "Closed BTCUSDT testnet position and cancelled open orders.",
            error: null,
          },
        },
      }),
    );

    renderAt(<App />, "/crypto");

    const accountCard = await screen.findByTestId("crypto-account-card");
    await within(accountCard).findByText("BTCUSDT");

    const accountCallsBefore = calls.filter(
      (c) => c.method === "GET" && c.url.pathname === "/api/crypto/account",
    ).length;

    const btcRow = within(accountCard).getByText("BTCUSDT").closest("tr");
    expect(btcRow).not.toBeNull();
    if (!btcRow) throw new Error("Expected BTCUSDT row");
    await user.click(within(btcRow).getByRole("button", { name: /^Close$/i }));

    // Confirmation modal must appear before calling the API
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByText(/Close testnet position/i)).toBeInTheDocument();
    expect(
      within(dialog).getByText(
        /Cancel open orders and market-close the BTCUSDT testnet position\?/i,
      ),
    ).toBeInTheDocument();
    expect(
      calls.some(
        (c) =>
          c.method === "POST" &&
          c.url.pathname === "/api/crypto/positions/BTCUSDT/close",
      ),
    ).toBe(false);

    await user.click(
      within(dialog).getByRole("button", { name: /Confirm close/i }),
    );

    await waitFor(() => {
      expect(
        calls.some(
          (c) =>
            c.method === "POST" &&
            c.url.pathname === "/api/crypto/positions/BTCUSDT/close",
        ),
      ).toBe(true);
    });

    await waitFor(() => {
      expect(
        calls.filter(
          (c) => c.method === "GET" && c.url.pathname === "/api/crypto/account",
        ).length,
      ).toBeGreaterThan(accountCallsBefore);
    });
  });

  it("flattens all open testnet positions after confirmation modal and reloads account", async () => {
    const user = userEvent.setup();
    const calls = mockApi(
      cryptoRoutes({
        "POST /api/crypto/positions/flatten": {
          body: {
            ok: true,
            cancelled_orders: true,
            closed_positions: ["BTCUSDT", "ETHUSDT"],
            errors: [],
          },
        },
      }),
    );

    renderAt(<App />, "/crypto");

    const accountCard = await screen.findByTestId("crypto-account-card");
    await within(accountCard).findByText("BTCUSDT");

    const accountCallsBefore = calls.filter(
      (c) => c.method === "GET" && c.url.pathname === "/api/crypto/account",
    ).length;

    await user.click(
      within(accountCard).getByRole("button", {
        name: /Flatten all testnet/i,
      }),
    );

    const dialog = await screen.findByRole("dialog");
    expect(
      within(dialog).getByText(/Flatten all testnet positions/i),
    ).toBeInTheDocument();
    expect(
      within(dialog).getByText(
        /Cancel all open Gate\.io testnet orders\/triggers and market-close every open position\?/i,
      ),
    ).toBeInTheDocument();
    expect(
      calls.some(
        (c) =>
          c.method === "POST" &&
          c.url.pathname === "/api/crypto/positions/flatten",
      ),
    ).toBe(false);

    await user.click(
      within(dialog).getByRole("button", { name: /Confirm flatten/i }),
    );

    await waitFor(() => {
      expect(
        calls.some(
          (c) =>
            c.method === "POST" &&
            c.url.pathname === "/api/crypto/positions/flatten",
        ),
      ).toBe(true);
    });

    await waitFor(() => {
      expect(
        calls.filter(
          (c) => c.method === "GET" && c.url.pathname === "/api/crypto/account",
        ).length,
      ).toBeGreaterThan(accountCallsBefore);
    });
  });

  it("includes SOLUSDT and SOLUSDT_SPOT across crypto selectors, shows micro mode badge, and renders micro paper card", async () => {
    mockApi(cryptoRoutes());
    renderAt(<App />, "/crypto");

    const riskCard = await screen.findByTestId("crypto-risk-preflight-card");
    expect(
      within(riskCard).getByText(/Micro mode ≤ \$100 · \$20 float cap/i),
    ).toBeInTheDocument();

    const microCard = await screen.findByTestId("crypto-micro-paper-card");
    expect(await within(microCard).findByText("MICRO MODE")).toBeInTheDocument();

    const chartCard = await screen.findByTestId("crypto-bars-chart-card");
    expect(within(chartCard).getByRole("radio", { name: "SOLUSDT" })).toBeInTheDocument();
    expect(within(chartCard).getByRole("radio", { name: "SOLUSDT_SPOT" })).toBeInTheDocument();

    const fundingPanel = await screen.findByTestId("crypto-funding-panel");
    expect(within(fundingPanel).getByRole("radio", { name: "SOLUSDT" })).toBeInTheDocument();

    const btCard = await screen.findByTestId("crypto-backtest-card");
    expect(within(btCard).getByRole("radio", { name: "SOLUSDT" })).toBeInTheDocument();

    const stepCard = await screen.findByTestId("crypto-run-step-card");
    expect(within(stepCard).getByRole("radio", { name: "SOLUSDT" })).toBeInTheDocument();

    const journalCard = await screen.findByTestId("crypto-journal-card");
    expect(within(journalCard).getByRole("radio", { name: "SOLUSDT" })).toBeInTheDocument();
    expect(within(journalCard).getByRole("radio", { name: "SOLUSDT_SPOT" })).toBeInTheDocument();
  });

  it("renders MarketMap intelligence strip and chart overlays, toggles visibility, and disables on M15", async () => {
    const user = userEvent.setup();
    const calls = mockApi(cryptoRoutes());
    renderAt(<App />, "/crypto");

    const chartCard = await screen.findByTestId("crypto-bars-chart-card");

    // MarketMap strip loads on default H4
    const strip = await within(chartCard).findByTestId("crypto-market-map-strip");
    expect(within(strip).getByText(/^Trend: UP$/)).toBeInTheDocument();
    expect(within(strip).getByText(/^Regime: trend$/)).toBeInTheDocument();
    expect(within(strip).getByText(/^D1 UP$/)).toBeInTheDocument();
    expect(within(strip).getByText(/^H4 UP$/)).toBeInTheDocument();
    expect(within(strip).getByText(/^H1 UP$/)).toBeInTheDocument();
    expect(within(strip).getByText(/Aligned Long/i)).toBeInTheDocument();
    expect(within(strip).getByText(/62500\.00/)).toBeInTheDocument();
    expect(within(strip).getByText(/65800\.00/)).toBeInTheDocument();
    expect(within(strip).getByText(/1\.6× avg/i)).toBeInTheDocument();
    expect(within(strip).getByText(/Crowded Longs/i)).toBeInTheDocument();
    expect(within(strip).getByText(/Squeeze Risk/i)).toBeInTheDocument();

    // Verify /api/crypto/market-map was requested with include_mtf=true
    expect(
      calls.some(
        (c) =>
          c.method === "GET" &&
          c.url.pathname === "/api/crypto/market-map" &&
          c.url.searchParams.get("include_mtf") === "true",
      ),
    ).toBe(true);

    // Chart received price lines (S/R) and markers (BOS + swings)
    const candleSeries = drawn.series.find((s) => s.kind === "candlestick");
    expect(candleSeries?.priceLines.length).toBeGreaterThanOrEqual(2);
    expect(candleSeries?.markers.length).toBeGreaterThanOrEqual(3);

    // Toggle MarketMap off -> hides strip
    const toggle = within(chartCard).getByRole("switch", { name: /MarketMap/i });
    expect(toggle).toBeChecked();
    await user.click(toggle);
    expect(toggle).not.toBeChecked();
    expect(
      within(chartCard).queryByTestId("crypto-market-map-strip"),
    ).not.toBeInTheDocument();

    // Toggle MarketMap back on -> strip returns
    await user.click(toggle);
    expect(
      await within(chartCard).findByTestId("crypto-market-map-strip"),
    ).toBeInTheDocument();

    // Switch to M15 -> MarketMap switch disabled with note
    await user.click(within(chartCard).getByRole("radio", { name: "M15" }));
    expect(toggle).toBeDisabled();
    expect(
      within(chartCard).queryByTestId("crypto-market-map-strip"),
    ).not.toBeInTheDocument();
  });

  it("supports spot_paper mode for SOLUSDT_SPOT in cycle runner, disables testnet, and reloads paper desk", async () => {
    const user = userEvent.setup();
    const baseJob = {
      id: "job-crypto-spot-paper-1",
      kind: "crypto_run_step",
      params: {
        spec: "crypto/crypto_trend_4h.yaml",
        symbol: "SOLUSDT_SPOT",
        execution_mode: "spot_paper",
        bars_source: "live",
      },
      status: "done",
      progress: 1,
      log: [],
      result: fx.cryptoRunStepSpotPaperResult,
      error: null,
      cancel_requested: false,
      created_at: "2024-01-05T00:00:00Z",
      started_at: "2024-01-05T00:00:01Z",
      finished_at: "2024-01-05T00:00:02Z",
    };

    const calls = mockApi(
      cryptoRoutes({
        "POST /api/crypto/run-step": { body: baseJob },
      }),
    );
    renderAt(<App />, "/crypto");

    const stepCard = await screen.findByTestId("crypto-run-step-card");
    await screen.findByTestId("crypto-micro-paper-card");

    // On default perp BTCUSDT, Spot Paper ($20) is disabled
    const spotPaperRadio = within(stepCard).getByRole("radio", {
      name: /Spot Paper \(\$20\)/i,
    });
    const testnetRadio = within(stepCard).getByRole("radio", {
      name: /Testnet/i,
    });
    expect(spotPaperRadio).toBeDisabled();
    expect(testnetRadio).not.toBeDisabled();

    // Select SOLUSDT_SPOT -> Testnet becomes disabled with helper note, Spot Paper enabled
    const solSpotRadio = within(stepCard).getByRole("radio", {
      name: "SOLUSDT_SPOT",
    });
    await user.click(solSpotRadio);

    expect(testnetRadio).toBeDisabled();
    expect(spotPaperRadio).not.toBeDisabled();
    expect(
      within(stepCard).getByText(/futures-only/i),
    ).toBeInTheDocument();

    // Select Spot Paper ($20) and run cycle
    await user.click(spotPaperRadio);

    const paperCallsBefore = calls.filter(
      (c) => c.method === "GET" && c.url.pathname === "/api/crypto/paper",
    ).length;

    await user.click(
      within(stepCard).getByRole("button", { name: /Run Crypto Cycle/i }),
    );

    await waitFor(() => {
      const stepCall = calls.find(
        (c) => c.method === "POST" && c.url.pathname === "/api/crypto/run-step",
      );
      expect(stepCall).toBeDefined();
      expect(stepCall?.body).toMatchObject({
        symbol: "SOLUSDT_SPOT",
        execution_mode: "spot_paper",
      });
    });

    // Paper desk reloads after spot_paper cycle finishes
    await waitFor(() => {
      expect(
        calls.filter(
          (c) => c.method === "GET" && c.url.pathname === "/api/crypto/paper",
        ).length,
      ).toBeGreaterThan(paperCallsBefore);
    });
  });

  it("renders *_SPOT symbols, Random-Entry Benchmark badges, and Filter Ablation Study table in Walk-Forward & Stress", async () => {
    const user = userEvent.setup();
    const validateWithTwoAblations = {
      ...fx.cryptoValidateResult,
      symbol: "SOLUSDT_SPOT",
      ablation: [
        ...fx.cryptoValidateResult.ablation,
        {
          block_name: "funding_filter",
          full_return_pct: 18.4,
          without_return_pct: 18.9,
          delta_return_pct: -0.5,
          full_max_drawdown_pct: 4.5,
          without_max_drawdown_pct: 4.4,
          full_trades: 34,
          without_trades: 36,
          helped: false,
          reason: "reduced net return by -0.50%",
        },
      ],
    };

    const calls = mockApi(
      cryptoRoutes({
        "POST /api/crypto/validate": {
          body: {
            id: "job-crypto-val-spot-1",
            kind: "crypto_validate",
            params: {
              spec: "crypto/crypto_trend_4h.yaml",
              symbol: "SOLUSDT_SPOT",
              n_folds: 3,
            },
            status: "done",
            progress: 1,
            log: [],
            result: validateWithTwoAblations,
            error: null,
            cancel_requested: false,
            created_at: "2024-01-05T00:00:00Z",
            started_at: "2024-01-05T00:00:01Z",
            finished_at: "2024-01-05T00:00:02Z",
          },
        },
      }),
    );

    renderAt(<App />, "/crypto");

    const btCard = await screen.findByTestId("crypto-backtest-card");
    // Directional backtest tab includes *_SPOT symbols
    expect(
      within(btCard).getByRole("radio", { name: "SOLUSDT_SPOT" }),
    ).toBeInTheDocument();

    // Switch to Walk-Forward & Stress tab, pick SOLUSDT_SPOT, run
    await user.click(
      within(btCard).getByRole("tab", { name: /Walk-Forward & Stress/i }),
    );
    const valPanel = within(btCard).getByRole("tabpanel");
    await user.click(
      within(valPanel).getByRole("radio", { name: "SOLUSDT_SPOT" }),
    );
    await user.click(
      within(valPanel).getByRole("button", {
        name: /Run Walk-Forward & Stress/i,
      }),
    );

    await waitFor(() => {
      const valCall = calls.find(
        (c) => c.method === "POST" && c.url.pathname === "/api/crypto/validate",
      );
      expect(valCall?.body).toMatchObject({ symbol: "SOLUSDT_SPOT" });
    });

    const valResult = await within(btCard).findByTestId(
      "crypto-validate-result",
    );

    // Random-Entry Benchmark section
    const randomSection = within(valResult).getByTestId(
      "crypto-random-entry-benchmark",
    );
    expect(
      within(randomSection).getByText(/Beats random median/i),
    ).toBeInTheDocument();
    expect(
      within(randomSection).getByText(/Beats random p90/i),
    ).toBeInTheDocument();
    expect(within(randomSection).getByText(/20 trials/i)).toBeInTheDocument();
    expect(within(randomSection).getByText("-2.10%")).toBeInTheDocument();
    expect(within(randomSection).getByText("+9.50%")).toBeInTheDocument();

    // Filter Ablation Study table
    const ablationSection = within(valResult).getByTestId(
      "crypto-ablation-study",
    );
    expect(within(ablationSection).getByText("trend_filter")).toBeInTheDocument();
    expect(within(ablationSection).getByText("Helped")).toBeInTheDocument();
    expect(
      within(ablationSection).getByText("funding_filter"),
    ).toBeInTheDocument();
    expect(
      within(ablationSection).getByText(/No edge \/ display only/i),
    ).toBeInTheDocument();
  });
});
