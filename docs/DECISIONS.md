# Architectural Decisions & Spec Reconciliations

This log records every place where `docs/M10-autonomy-learning.pdf` or `docs/crypto-micro-strategy.pdf` (rev 2) differs from the existing repository, per the spec rule: *"Where this document and the existing code disagree, pm logs the difference in `docs/DECISIONS.md` before building."*

---

## DEC-001: Exchange is Gate.io API v4 (not Bybit)
- **Context:** `M10-autonomy-learning.pdf` references Bybit; `crypto-micro-strategy.pdf` (rev 2) updates the exchange to Gate.io (`BybitBroker` -> `GateBroker`).
- **Decision:** All crypto market data, spot/futures execution, funding rates, and open interest use **Gate.io API v4**.
- **Verified hosts (live on owner's network):**
  - Public REST (spot + futures): `https://api.gateio.ws/api/v4`
  - Unified Testnet REST: `https://api-testnet.gateapi.io/api/v4` (NOTE: legacy `fx-api-testnet.gateio.ws` returned `401 Unauthorized` for the owner's testnet key and MUST NOT be used).
  - Native WebSockets: `wss://fx-ws.gateio.ws/v4/ws/usdt` (`futures.book_ticker`) and `wss://api.gateio.ws/ws/v4/` (`spot.book_ticker`).

## DEC-002: Extend Audited `httpx` + `websockets` Gate.io Adapters (not `gate-api` SDK)
- **Context:** `crypto-micro-strategy.pdf` §2 mentions the official `gate-api` Python SDK.
- **Decision:** Keep and extend our lean, `mypy --strict`, `risk-officer`-audited `httpx` + HMAC-SHA512 + `websockets` adapters ([gateio_public.py](../src/desk/market_data/infrastructure/gateio_public.py), [gateio_ws.py](../src/desk/market_data/infrastructure/gateio_ws.py), [gateio_broker.py](../src/desk/trading/infrastructure/gateio_broker.py)) with Spot rules, fees, and Open Interest endpoints (`/spot/currency_pairs/{pair}`, `/futures/usdt/contract_stats`, and spot order/trigger endpoints) rather than adding an untyped Swagger SDK.

## DEC-003: Live Gate.io Spot Fees & Minimum Order Amounts
- **Verified live from `GET /spot/currency_pairs/{pair}` on 2026-12-30:**
  - `BTC_USDT`: `fee = 0.2%` per side (`0.4%` round-trip), `min_quote_amount = 3 USDT`, `min_base_amount = 0.000001`, `amount_precision = 6`, `precision = 1`.
  - `ETH_USDT`: `fee = 0.2%` per side, `min_quote_amount = 3 USDT`, `min_base_amount = 0.001`, `amount_precision = 4`, `precision = 2`.
  - `SOL_USDT`: `fee = 0.2%` per side, `min_quote_amount = 3 USDT`, `min_base_amount = 0.001`, `amount_precision = 3`, `precision = 2`.
- **Decision:** Always read fee rates and instrument minimums from Gate.io API (falling back conservatively to `0.2%` per side and `3 USDT` minimum quote amount when offline) and use them in every cost, 8× fee test, and sizing calculation.

## DEC-004: Two-Step Exchange Stop-Loss Placement on Gate.io
- **Context:** `M10-autonomy-learning.pdf` §2.2 #7 requests order + stop-loss in one request.
- **Decision:** Gate.io v4 does not accept a stop-loss inside `POST /futures/usdt/orders` or `POST /spot/orders`; stop triggers are submitted via `/price_orders`. Every live/testnet entry uses our audited safety sequence: submit entry -> immediately submit stop trigger -> post-fill verify -> on failure, rollback close (and engage `KILL_CRYPTO` + `emergency_cancel_and_close_all()` if rollback fails). Stop-tightening always places the NEW trigger BEFORE cancelling superseded trigger IDs; position closes always submit the market close BEFORE deleting stop triggers.

## DEC-005: Preserving Rule 4 ("Desk Can Only Reduce") Under Micro-Mode Sizing
- **Context:** `crypto-micro-strategy.pdf` §4.2 lists `base 1.5% × strategy confidence (0.5–1.5)` up to `3.0%`, while `AGENTS.md` Rule 4 mandates that multipliers upstream of the risk engine are strictly in `[0, 1]`.
- **Decision:** In Micro Mode (`equity <= 100 USDT`), the owner-set risk ceiling in `config/crypto_risk.yaml` is `max_risk_pct: 3.0` (`base_risk_pct: 1.5`). Strategy confidence, score tier, and regime fit scale strictly inside `[0, 1]` of the ceiling, and anti-martingale halves base risk after a `10%` drawdown until a new equity high. Above `$100` equity, limits tighten automatically back to normal crypto bounds (`risk_pct <= 1.0%`, `daily 3%`, `weekly 6%`, `max_drawdown 15%`).

## DEC-006: Spot Cash Utilization Cap & Virtual Capital Cap (`capital_cap_usdt`)
- **Context:** Gate.io testnet provides a fixed `1,000 USDT` faucet that cannot be withdrawn via trade-only keys, and Spot trading has zero leverage.
- **Decision:** `config/crypto_risk.yaml` supports an optional owner-only `micro_mode.capital_cap_usdt` (e.g. `20 USDT`) so the desk tracks effective equity against the owner's chosen small starting float instead of the full testnet faucet. Spot sizing additionally caps position notional by available USDT cash so concurrent positions never exceed cash balance.

## DEC-007: Isolated Crypto Persistence & DDD Layout
- **Context:** Rev 2 writes `fxdesk/desk/structure/`; M10 writes "journal DB" and "dashboard over WebSocket".
- **Decision:**
  - All modules live under `src/desk/<context>/{domain,application,infrastructure}/` adhering strictly to all 6 `import-linter` contracts in `pyproject.toml`.
  - Forex (`config/risk.yaml`, `runtime/desk.db`, `INSTRUMENTS`, FX brokers/strategies) remains 100% isolated and untouched.
  - Live dashboard updates use SSE (`/api/crypto/stream`, backed by Gate.io native WebSockets).
  - Multi-loop autonomous processes (M10 Phase 4) will run inside a single supervised async process with the 60s health watchdog running separately (reading heartbeats only) to avoid SQLite multi-writer lock contention.
