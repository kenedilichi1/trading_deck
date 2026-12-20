# M3 design: Dashboard v1

The owner's window into the desk. It is read-only, apart from one action: engaging the kill switch. It reads the journal, risk state and events that M2 writes. Until M5 there is no live desk, so the dashboard mainly shows **replay runs** (`runtime/replays/*.db`) and, once it exists, `runtime/desk.db`.

**Done when:**
- Overview, Decisions, Journal and System pages work against a replay database.
- The kill-switch button engages the switch.
- DEMO or LIVE is shown on every page.
- There are tests on both sides.
- The owner can run it with one command.

## Architecture

```
browser ── http://127.0.0.1:8765 ──> FastAPI (entrypoints/api) ──> read models ──> SQLite (one db per run)
                                       └── serves dashboard/dist (the built React app)
```

- **API:** FastAPI in `src/desk/entrypoints/api/`. Routes are thin; queries live in read-model functions in each context's `infrastructure` (SQL), returning pydantic response models. It is launched by `desk dashboard [--port 8765]`, which binds **127.0.0.1 only**. M3 has no authentication: it is one owner on their own machine. On the Linux server (M5) the dashboard is reached through Tailscale and is never exposed publicly.
- **Frontend:** React, TypeScript strict and Vite in `dashboard/`, with lightweight-charts for the price and equity charts. In development Vite proxies `/api` to the API. `pnpm build` writes `dashboard/dist`, which the API serves at `/`.
- **Choosing a database:** `GET /api/runs` lists `runtime/desk.db` (if present) and each `runtime/replays/*.db` with its account id, time span and trade count. Every other endpoint takes `?run=<id>`, which resolves only to a file in that list, never an arbitrary path.

## New data: equity marks

Migration `0004_equity_marks.sql` adds `equity_marks (account_id, time, balance, equity, currency)` with primary key `(account_id, time)`. The desk loop records one mark per bar close (idempotent), and the replay therefore fills it. The Overview's equity curve and drawdown come from it.

## API (all GET unless noted; JSON; money as strings)

| Endpoint | Returns |
|---|---|
| `/api/runs` | available runs (id, label, kind `desk`/`replay`, account_id, first/last time) |
| `/api/overview?run=` | account mode (from the risk policy), balance and equity, today's P&L against the daily limit, the week's against the weekly limit, drawdown against the maximum, open positions, kill-switch state, last bar processed |
| `/api/equity?run=` | the equity marks (time, equity, balance) |
| `/api/decisions?run=&outcome=&limit=&before=` | decisions newest first: time, strategy, symbol, side, outcome, risk reasons, units, bull and bear case (empty until M4), and the linked order status |
| `/api/decisions/{id}?run=` | one decision in full, plus its order intent and fills |
| `/api/trades?run=` | round trips built from fills: entry and exit time and price, side, units, P&L, exit reason |
| `/api/bars?run=&symbol=&timeframe=&start=&end=` | bars from the Parquet store, for the trade chart |
| `/api/system?run=` | risk policy summary (limits, leverage cap, or "not set"), kill switch, recent events, data freshness (last stored bar per timeframe), database schema version |
| `POST /api/kill-switch` `{reason}` | engages the kill switch for the run's environment: `runtime/KILL` for the desk, the replay's own flag file for a replay. It records an event and is idempotent. |

There is **no endpoint to clear the kill switch**: clearing stays owner-only through `desk kill --clear` at a terminal. A request from another website can at most engage the switch, which is the safe direction, so M3 adds no CSRF token. The API still rejects requests whose `Origin` header is not its own.

## Pages

- **Overview:**
  - equity curve with drawdown shading
  - balance and equity
  - three limit gauges (day, week, drawdown) showing used against allowed
  - open positions with stop, target and unrealised P&L
  - the kill-switch state
- **Decisions:**
  - a filterable table (outcome, strategy, date)
  - for each row: signal, verdict and reasons, bull case, bear case, order status
  - a detail view with the price chart around the signal
- **Journal:**
  - closed trades with P&L and exit reason
  - for each trade, a lightweight-charts candle chart with entry and exit markers and the stop line
- **System:**
  - risk policy and limits (the leverage cap is shown prominently when it is not set)
  - kill-switch state with the **Engage kill switch** button: it asks for confirmation and a reason
  - recent events
  - data freshness and schema version

**Every page:**
- a header showing **DEMO** (calm) or **LIVE** (red), from `account_mode`;
- the selected run;
- a red banner whenever the kill switch is engaged.

## Testing

- **API:** pytest with FastAPI's TestClient against a database built by a short synthetic replay (reuse the replay test fixtures). Covers each endpoint, run-id validation (path traversal is rejected), kill-switch engage writing the flag and the event, the Origin check, and the absence of any clear endpoint.
- **Frontend:**
  - Vitest and Testing Library per page, against mocked API responses: the DEMO/LIVE badge, the kill-switch confirm flow, the empty states, the decision detail.
  - `pnpm build`, `pnpm typecheck` and `pnpm lint` run in CI.
- **API and frontend together:** FastAPI's response models are exported as an OpenAPI schema, and the frontend's types are generated from it (`openapi-typescript`), so the API and UI cannot drift.
