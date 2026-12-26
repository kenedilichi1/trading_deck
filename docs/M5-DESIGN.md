# M5 design: broker demo live (cTrader Open API)

M5 connects the deterministic desk to a broker's **cTrader demo account** via the official cTrader Open API, hardens execution and risk safety from the M2/M3 reviews, and prepares unattended operation on macOS and a small Linux server.

All non-negotiable rules hold:
- **Rule 5:** Every order carries a stop-loss; `CTraderBroker` refuses any order without one, and `Executor` verifies the stop after every fill.
- **Rule 6:** `account_mode: demo` by default. `demo` connects only to `demo.ctraderapi.com:5035`; `live` connects only to `live.ctraderapi.com:5035`. The adapter refuses a live account ID in demo mode (and vice versa).
- **Rule 8:** The kill switch is checked at startup and before every action.
- **Credentials:** Open API client ID/secret, OAuth tokens, and account IDs live in `.env` only, never in the repo or logs.

**Delivery phases:**
- **M5a — Execution & risk safety hardening:** Post-fill realised-risk check, `never_seen` grace window in `Executor`, `RiskBook` day/week-start equity recovery from broker fills after a missed 17:00 New York roll.
- **M5b — cTrader Open API adapter & OAuth helper:** `CTraderConfig`, strict demo/live host resolver, `CTraderTransport` protocol, `CTraderBroker` implementing `Broker`, OAuth authorization/refresh helper, optional thin SDK transport.
- **M5c — Live-loop entrypoint & runbook:** `desk live` runner with startup reconciliation and clean shutdown, plus `docs/RUNBOOK-M5.md` covering setup, Mac/Linux deployment, backups, and emergency stops.

## M5a — Execution & risk safety hardening

1. **Realised-risk check after fill (`trading/application/executor.py`):**
   - `Executor` accepts an optional `max_realised_risk: Callable[[Position], Decimal] | None = None` (or `risk_limit_check: Callable[[Position], str | None] | None = None` — returning a non-empty breach reason triggers immediate close).
   - After confirming a held position has a valid stop on the losing side of entry, `Executor._settle_fill` calls the check. If it returns a breach reason (e.g. entry slippage pushed risk-at-stop above `max_risk_pct` of equity), `Executor` closes the position immediately, records a `realised_risk_breached_closed` event, and moves the intent to `closed`.
   - Keeping the check as an injected predicate preserves the DDD import contract (`desk.trading` does not import `desk.risk`).

2. **`never_seen` grace period (`trading/application/executor.py`):**
   - `Executor` accepts `never_seen_grace_seconds: float = 0.0` (callers in live mode set e.g. `30.0`).
   - When `_resolve` sees `order_status == "never_seen"`, if `now - max(intent.created_at, intent.updated_at)` is less than the grace window, the intent stays `unknown` (moving `pending` → `unknown` if needed) instead of immediately marking `rejected_by_broker`, and records a `reconciled_deferred` event.
   - Once the grace window has elapsed, it transitions to `rejected_by_broker` as before.

3. **Missed-roll equity recovery (`risk/domain/book.py`):**
   - Add `RiskBook.recover(account, now, fills_since_roll, *, roll_boundary_equity=...)` or a pure helper `reconstruct_roll_equity(current_equity: Money, fills_since_boundary: Sequence[Fill]) -> Money`:
     - Starting from current equity, subtract the net realised P&L of fills closed at or after the missed 17:00 New York roll boundary (`sum(f.realised_pnl)`).
     - `RiskBook.update(..., fills=...)` (optional keyword, default empty) uses that reconstructed baseline when `today > self.trade_date` and `now - roll_start` exceeds a downtime gap, or provides a dedicated pure method `recover_from_fills(account, now, *, day_fills, week_fills)` used at startup so existing deterministic `update` behaviour is completely preserved.

## M5b — cTrader Open API adapter (`src/desk/trading/infrastructure/ctrader/`)

1. **`config.py`:**
   - `CTRADER_DEMO_HOST = "demo.ctraderapi.com"`, `CTRADER_LIVE_HOST = "live.ctraderapi.com"`, `CTRADER_PORT = 5035`.
   - `resolve_host(account_mode: Literal["demo", "live"]) -> tuple[str, int]` picks host purely from `account_mode`.
   - `CTraderConfig` (pydantic `Record`, secrets masked in `__repr__`) + `load_ctrader_config(env, account_mode)`.
   - `AccountModeMismatchError` raised when `account.is_live` disagrees with `account_mode`.

2. **`transport.py`:**
   - `CTraderTransport` `Protocol` defining the minimal request/response operations needed by `CTraderBroker`:
     - `account_info()`, `spot_quote(symbol)`, `open_positions()`, `deals_since(since)`, `symbol_spec(symbol)`, `place_market_order(...)`, `amend_position_sltp(...)`, `close_position(...)`, `order_by_client_id(client_id)`.
   - All transport dataclasses use `Decimal` / integer pipettes / UTC `datetime`.

3. **`broker.py`:**
   - `CTraderBroker` satisfies `desk.trading.application.ports.Broker`.
   - Verifies `account.is_live == (account_mode == "live")` on initialization/account fetch.
   - Refuses `place_market_order` if `request.stop_price` is missing/non-positive or on the wrong side of the quote.
   - Converts absolute `stop_price` → relative distance in 1/100000 price units (integer, rounded conservatively toward the entry) for cTrader market orders.
   - Converts `units` (base currency units) → cTrader volume cents (`units * 100`) using integer math only.
   - Enforces tighten-only stops in `modify_stop`.
   - Maps broker rejections, duplicates, and timeouts to `OrderRejected`, `DuplicateOrder`, and `OrderStatusUnknown`.

4. **`oauth.py`:**
   - `build_authorize_url(client_id, redirect_uri, scope="trading") -> str`.
   - `exchange_code(...)` and `refresh_tokens(...)` over `httpx` (timeout enforced, secrets never logged).
   - `write_tokens_to_env(path, access_token, refresh_token)` atomic temp-file replacement preserving other lines.

## M5c — Runner & runbook

1. **`src/desk/entrypoints/cli/live.py`:**
   - Registers `desk live` command (defaults to `--risk-config config/risk.yaml`, `--db runtime/desk.db`).
   - Fails closed if: risk policy invalid, kill switch engaged, `leverage.max_leverage` unset, or cTrader credentials missing/mismatched.
   - Connects `CTraderBroker` with host chosen strictly from `policy.account_mode`.
   - Calls `executor.reconcile(account_id)` on startup before evaluating any signals.
   - Supports `--check-only` (verifies credentials, account mode match, and prints account summary without entering the loop).

2. **`docs/RUNBOOK-M5.md`:**
   - Step-by-step setup for cTrader ID, Open API app, OAuth token bootstrap, `.env` layout, Mac Docker run, Linux server deployment, SQLite single-writer rule, backup checklist, and emergency stop / kill-switch procedures.

## Out of scope for M5

- Automatic promotion from demo to live (owner-only manual edit of `config/risk.yaml`).
- Adding GBP/USD or USD/JPY (M7).
- Live LLM brain (M8, optional).
