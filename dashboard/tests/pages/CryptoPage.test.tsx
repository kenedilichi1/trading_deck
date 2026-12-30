import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeAll, describe, expect, it } from "vitest";
import { App } from "@/App";
import * as fx from "@tests/support/fixtures";
import { mockApi, renderAt } from "@tests/support/mockApi";
import { preloadPages } from "@tests/support/preloadPages";
import { baseRoutes } from "@tests/support/routes";

beforeAll(async () => {
  await preloadPages();
}, 60_000);

function cryptoRoutes(overrides: Record<string, unknown> = {}) {
  return baseRoutes({
    "GET /api/crypto/status": { body: fx.cryptoStatus },
    "GET /api/crypto/funding": (call: { url: URL }) => {
      const sym = call.url.searchParams.get("symbol") ?? "BTCUSDT";
      return {
        body: sym === "ETHUSDT" ? fx.cryptoFundingEth : fx.cryptoFundingBtc,
      };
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
});
