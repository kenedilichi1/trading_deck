# M9 — Crypto (Gate.io v4) Design Contract

Adds crypto trading (Gate.io API v4, testnet-first) alongside the existing Forex desk while keeping **all Forex behavior, configs, tests, and risk budgets completely isolated and unchanged**.

## Non-Negotiable Safety Rules (Crypto)

1. **Separate risk budget from Forex:** crypto uses its own owner-only config (`config/crypto_risk.yaml`) and kill-switch flag (`runtime/KILL_CRYPTO`), plus global kill-all (`runtime/KILL`). A loss in one market never eats the other's risk budget.
2. **Tighter crypto limits:** `0.5%` risk per trade (`1.0%` max), stop-loss placed on the exchange with every entry, leverage capped at `2×` (start `1×`), `3%` daily loss limit (resets **00:00 UTC**), `6%` weekly, `15%` max drawdown triggers the crypto kill switch, max `2` open positions, BTC + ETH combined risk counts as one correlated group.
3. **API key hygiene:** trade-only keys (refuse any key with withdrawal permission); testnet by default (`paper` / `testnet` / `live`).
4. **Benchmark to beat:** simple BTC buy-and-hold on risk-adjusted terms. No meme coins; BTC and ETH first, SOL only in stage 2.

## Phased Rollout

- **M9a — Foundation & Public Market Data (done, PR #49):**
  - Extend `Currency` in `src/desk/shared/domain/money.py` to support 3–5 letter currencies (`USDT`, `USDC`) without changing FX behavior.
  - Extend `Instrument` in `src/desk/market_data/domain/instrument.py` with `market_kind: Literal["fx", "crypto_spot", "crypto_perp"] = "fx"` and fractional quantity metadata (`min_qty: Decimal | None`, `qty_step: Decimal | None`), preserving all existing FX helpers and `INSTRUMENTS`.
  - Add `CRYPTO_INSTRUMENTS` (`BTCUSDT`, `ETHUSDT` perpetuals; `BTCUSDT_SPOT`, `ETHUSDT_SPOT` spot) with a helper `get_crypto_instrument()`. Keep `INSTRUMENTS` FX-only so existing `RiskPolicy.allowed_pairs` validation stays strictly FX until `crypto_risk.yaml` lands.
  - Add `FundingRate` domain record in `src/desk/market_data/domain/funding.py`.
  - Add Gate.io API v4 public REST market-data adapter (`src/desk/market_data/infrastructure/gateio_public.py`) for historical klines (`M15`, `H1`, `H4`, `D1`) and 8-hour funding-rate history — pure public endpoints, no API key required, fully tested with offline fixtures.
- **M9b — Crypto Cost Model, Benchmark & Strategies A/C (done, PR #50):**
  - Pure `Decimal` crypto position sizing (`src/desk/risk/domain/crypto_sizing.py`) with fractional `min_qty`/`qty_step`, percentage fees, slippage bps, and leverage cap (`<= 2×`, default `1×`).
  - Gate.io historical range pagination (`fetch_klines_range`, `fetch_funding_range`) and Parquet funding-rate persistence (`src/desk/market_data/infrastructure/funding_store.py`).
  - Crypto backtest engine (`src/desk/research/domain/crypto_backtest.py`) with percentage maker/taker fees (`0.02%`/`0.055%` perp, `0.10%` spot), percentage slippage, and 8-hour perpetual funding accrual.
  - UTC-365 metrics and BTC buy-and-hold benchmark (`src/desk/research/domain/crypto_benchmark.py`).
  - Crypto starter specs in `strategies/crypto/`: Strategy A (`crypto_trend_4h.yaml`, 4H BTC/ETH trend following) and Strategy C (`crypto_range_1h.yaml`, 1H BTC/ETH range trading), validated strictly against `CRYPTO_INSTRUMENTS`.
- **M9c — Dashboard Crypto Views (done, PR #51):**
  - Crypto API routes (`src/desk/entrypoints/api/routes/crypto.py`) for `/api/crypto/status`, `/api/crypto/funding`, `/api/crypto/fetch` (background `crypto_fetch` job), and split kill-switch endpoints (`/api/forex/kill-switch`, `/api/crypto/kill-switch` for `runtime/KILL_CRYPTO`, and `/api/kill-switch/global` for `runtime/KILL`).
  - Dashboard top-level `All | Forex | Crypto` market switcher, per-market mode badges (`Demo` / `Crypto · Paper`), `/crypto` Funding & Strategies page with **Fetch Gate.io data**, and split **Kill Forex / Kill Crypto / Kill All** controls on `/safety`.
- **M9d — `GateBroker` (Testnet First), Crypto Risk Policy & Strategy B (done, PR #52; migrated to Gate.io v4):**
  - Separate owner-only crypto risk config (`config/crypto_risk.yaml`), domain policy + UTC-roll `CryptoRiskBook` + `evaluate_crypto_risk` (`src/desk/risk/domain/crypto_policy.py`), and fail-closed loader (`src/desk/risk/infrastructure/crypto_policy_file.py`).
  - Authenticated Gate.io API v4 `GateBroker` & `DryRunGateBroker` (`src/desk/trading/infrastructure/gateio_broker.py`): testnet by default, API-key permission check refusing any withdrawal/transfer permission, mandatory exchange stop-loss trigger order on every entry (with reduce-only close rollback on failure), and cancel-all/close-all emergency kill-switch handler.
  - Strategy B two-leg spot + perp funding-rate capture simulator (`src/desk/research/domain/funding_capture.py`) with realistic spot/perp fees, slippage, 8h funding accrual, margin-buffer liquidation protection, and BTC buy-and-hold comparison.
- **M9e — Dashboard Crypto Backtesting, Strategy B Runner & Testnet Preflight (done, PR #53):**
  - Wire `config/crypto_risk.yaml` into `GET /api/crypto/status` (real mode, risk limits, fail-closed policy errors).
  - Dashboard background jobs & routes for `POST /api/crypto/backtest` (Strategies A & C vs. BTC buy-and-hold), `POST /api/crypto/funding-capture` (Strategy B vs. BTC buy-and-hold), and read-only `POST /api/crypto/preflight` (Gate.io testnet API-key hygiene check, refusing live mode and never leaking secrets).
  - `/crypto` UI cards: `CryptoRiskPreflightCard` (limits + Testnet Preflight runner) and `CryptoBacktestCard` (Strategies A & C and Strategy B runners with benchmark comparison).
- **M9f — Crypto Testnet Executor, Post-Fill Stop Verification & Runner (done, PR #54 + PR #58 Gate.io swap):**
  - `CryptoBrokerPort` (`src/desk/trading/application/crypto_ports.py`) decoupling application layer from broker adapters.
  - `CryptoExecutor` (`src/desk/operations/application/crypto_executor.py`) enforcing `evaluate_crypto_risk` last, mandatory post-fill stop-loss verification via `open_positions()` (emergency cancel-all/close-all + engage `KILL_CRYPTO` if stop is missing, wrong-side, or too wide), and full decision journaling.
  - `CryptoLiveRunner` (`src/desk/operations/application/crypto_runner.py`) enforcing testnet/dry-run by default (refuses `live` without explicit `allow_live=True`), UTC book roll, heartbeat, and emergency flatten on kill switch, plus durable `JsonlCryptoDecisionJournal`.
- **M9g — Crypto Candlestick Charts & Decision Journal on `/crypto` (this milestone):**
  - Read-only `GET /api/crypto/bars` (stored Gate.io candles reusing `BarView` for `CandleChart`) and `GET /api/crypto/journal` (newest-first `JsonlCryptoDecisionJournal` entries with outcome & symbol filtering).
  - `/crypto` UI cards: `CryptoBarsChartCard` (symbol/timeframe switcher + `CandleChart`) and `CryptoJournalCard` (outcome/symbol filters, sizing, stop-loss, bull/bear cases, reasons, and `KILL` badge).
