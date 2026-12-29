# M9 — Crypto (Bybit) Design Contract

Adds crypto trading (Bybit V5, testnet-first) alongside the existing Forex desk while keeping **all Forex behavior, configs, tests, and risk budgets completely isolated and unchanged**.

## Non-Negotiable Safety Rules (Crypto)

1. **Separate risk budget from Forex:** crypto uses its own owner-only config (`config/crypto_risk.yaml`) and kill-switch flag (`runtime/KILL_CRYPTO`), plus global kill-all (`runtime/KILL`). A loss in one market never eats the other's risk budget.
2. **Tighter crypto limits:** `0.5%` risk per trade (`1.0%` max), stop-loss placed on the exchange with every entry, leverage capped at `2×` (start `1×`), `3%` daily loss limit (resets **00:00 UTC**), `6%` weekly, `15%` max drawdown triggers the crypto kill switch, max `2` open positions, BTC + ETH combined risk counts as one correlated group.
3. **API key hygiene:** trade-only keys (refuse any key with withdrawal permission); testnet by default (`paper` / `testnet` / `live`).
4. **Benchmark to beat:** simple BTC buy-and-hold on risk-adjusted terms. No meme coins; BTC and ETH first, SOL only in stage 2.

## Phased Rollout

- **M9a — Foundation & Public Market Data (this milestone):**
  - Extend `Currency` in `src/desk/shared/domain/money.py` to support 3–5 letter currencies (`USDT`, `USDC`) without changing FX behavior.
  - Extend `Instrument` in `src/desk/market_data/domain/instrument.py` with `market_kind: Literal["fx", "crypto_spot", "crypto_perp"] = "fx"` and fractional quantity metadata (`min_qty: Decimal | None`, `qty_step: Decimal | None`), preserving all existing FX helpers and `INSTRUMENTS`.
  - Add `CRYPTO_INSTRUMENTS` (`BTCUSDT`, `ETHUSDT` perpetuals; `BTCUSDT_SPOT`, `ETHUSDT_SPOT` spot) with a helper `get_crypto_instrument()`. Keep `INSTRUMENTS` FX-only so existing `RiskPolicy.allowed_pairs` validation stays strictly FX until `crypto_risk.yaml` lands.
  - Add `FundingRate` domain record in `src/desk/market_data/domain/funding.py`.
  - Add Bybit V5 public REST market-data adapter (`src/desk/market_data/infrastructure/bybit_public.py`) for historical klines (`M15`, `H1`, `H4`, `D1`) and 8-hour funding-rate history — pure public endpoints, no API key required, fully tested with offline fixtures.
- **M9b — Crypto Cost Model, Benchmark & Strategies A/C:** percentage maker/taker fees (`0.02%`/`0.055%` perp, `0.10%` spot), 8h funding accrual, BTC buy-and-hold benchmark, Strategy A (4H BTC/ETH trend following) and Strategy C (range trading).
- **M9c — Dashboard Crypto Views:** `All | Forex | Crypto` top switcher, per-market mode banners, Funding panel, Kill Forex / Kill Crypto / Kill All.
- **M9d — `BybitBroker` (`pybit`, testnet first) & Strategy B:** testnet connector wrapped in `DryRunBroker`, API-key permission check (no withdrawal), cancel-all/close-all kill switch, and two-leg spot+perp funding capture.
