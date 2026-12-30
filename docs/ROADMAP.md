# Roadmap

Each milestone ends with a demo for the owner and a go/no-go before the next starts. `pm` writes each milestone's task list here when it begins.

| # | Milestone | Done when | Status |
|---|---|---|---|
| M0 | Foundations | Repo, tooling, CI, shared data formats, paper broker, database | Done |
| M1 | Data + building blocks | EUR/USD history, indicators, all building blocks, strategy validator, first starter strategies backtested | Done |
| M2 | Risk + execution + journal | Risk engine, replay runs end to end, journal, kill switch | Done |
| M3 | Dashboard v1 | Overview, Decisions, Journal, System pages; kill switch in the UI | Done |
| M4 | Algorithmic desk + news engine | Scrapers, shock detector, scorers, confluence, devil's advocate, desk head, News page | Done (pending owner demo) |
| M5 | Broker demo live | cTrader demo account, on the Mac then the Linux server, running unattended for 2 weeks, runbook | In progress |
| M6 | Research lab | Strategy inbox workflow, full starter pack, walk-forward + stress tests, Strategies page with owner approval | |
| M7 | Expansion | GBP/USD and USD/JPY, per-currency exposure, multi-strategy view | |
| M8 | Optional LLM brain | Only if budget allows and a demo A/B test shows it helps | |
| M9 | Crypto (Gate.io v4) | Separate crypto risk budget, Gate.io v4 public history + funding, crypto cost model & BTC benchmark, testnet `GateBroker`, dashboard `All \| Forex \| Crypto` views ([M9-CRYPTO-DESIGN.md](M9-CRYPTO-DESIGN.md)) | Done (pending owner demo) |

Small real money comes only after a strategy holds up on demo, with an amount the owner can afford to lose completely.

## M0 — Foundations

- [x] Repo, git, layout, CLAUDE.md, build-team agents (`.claude/agents/`)
- [x] Tooling: uv, ruff, mypy strict, pytest
- [x] Docker: `Dockerfile` + `compose.yaml`; config mounted read-only; `make docker-check`
- [x] CI: GitHub Actions (needs a GitHub remote to run)
- [x] `config/risk.yaml` with a validated, fail-closed loader (`src/desk/risk/infrastructure/policy_file.py`)
- [x] Strategy intake: `strategies/PROMPT.md`, `strategies/inbox/`, five baseline configs
- [x] DDD structure: bounded contexts with domain/application/infrastructure layers, enforced by import-linter in CI ([ARCHITECTURE.md](ARCHITECTURE.md))
- [x] Shared data formats: `Money`, instruments, quotes, bars, signals, orders, positions, fills, account state, assessments, risk verdicts, decisions
- [x] Paper broker behind the `Broker` port the cTrader adapter will implement (stops tighten-only, idempotent client ids, money in cents)
- [x] SQLite (WAL) with numbered migrations; `Journal` port with a SQLite adapter (replays are no-ops, conflicts raise)
- [x] `desk` CLI: `check`, `init-db`
- [x] Reviewer findings fixed test-first
- [x] Risk-officer sign-off (APPROVE after fixes; kill-switch check now fails closed)
- [ ] Owner demo + go/no-go for M1

### M0 demo (for the owner, about 10 minutes)

1. `make check`: lint, import contracts (4 kept), mypy, 114 tests, all green.
2. `uv run desk check`: shows DEMO mode, EURUSD only, 0.5% (max 1%), the 2/5/10% loss limits, kill switch off.
3. `touch runtime/KILL && uv run desk check`: kill switch shows ENGAGED. Then `rm runtime/KILL` (only you clear it).
4. Copy `config/risk.yaml` to a temporary file, add a second `max_risk_pct: 50` line under `per_trade`, then run `uv run desk check --risk-config <copy>`. It must refuse with "no trading allowed".
5. `make docker-check`: the same checks inside the container, with config mounted read-only; creates `runtime/desk.db`.
6. Skim `docs/ARCHITECTURE.md` (contexts and glossary) and `tests/trading/infrastructure/test_paper_broker.py` (how the paper broker fills, stops and rejects).

Not in M0 by design: no market data, strategies, risk manager or trading loop yet. Those are M1 and M2.

## M1 — Data + building blocks

Design contract: [M1-DESIGN.md](M1-DESIGN.md). Branch `m1-data-and-building-blocks`. Test-first throughout.

- [x] Contracts: bar frame (`market_data/domain/bars.py`), block interfaces (`strategies/domain/blocks/base.py`), `research` context registered with import-linter (pm)
- [x] **A. Market data** (backend): resampling with NY-close H4/D1; source and store ports; idempotent ingest; Dukascopy and CSV adapters; Parquet store; `desk data` CLI module
- [x] **B. Indicators + blocks** (quant): indicators checked against TA-Lib; all 26 blocks with no-lookahead property tests; registry; PROMPT.md ↔ registry test
- [x] **C. Spec, validator, engine** (quant): `StrategySpec`, YAML loader, inbox validator; bar-by-bar engine with costs; metrics; reports; `desk strategy` / `desk backtest` CLI module
- [x] Integration: wire CLI, run validator on baselines, end-to-end backtest on fixture data (pm). Sanity check: on a pure random walk every baseline loses slightly after costs, as it should
- [ ] Owner runs `desk data fetch` (needs network) and `desk backtest --baselines` on real EUR/USD history
- [x] Reviewer findings and risk-officer blockers fixed test-first; risk-officer APPROVE (final re-audit at a02ca15)
- [ ] Owner demo + go/no-go for M2

### M1 demo (for the owner, about 30 minutes plus download time)

1. `make check`: everything green (745 tests).
2. `uv run desk strategy validate`: the five baselines are OK; daily_trend_carry warns that it needs rate data (M4).
3. `uv run desk data fetch --symbol EURUSD --start 2024-01-02 --end 2024-01-05` (needs network). Check `uv run desk data status --symbol EURUSD`: there should be five D1 bars per full week, and the source should be `dukascopy`.
4. **Check the decoder against reality (required before any promotion).** Pick two or three minutes on one day and compare their open, high, low and close with Dukascopy's own chart or historical export. If the fetch fails with "open and close look swapped" or "field order", stop and tell the pm.
5. `uv run desk data fetch --symbol EURUSD --start 2015-01-01 --end 2025-12-31`. This is about 4,000 days at two files a day, roughly an hour. It can be resumed: re-running skips the days already stored.
6. `uv run desk backtest --baselines`: real results for four baselines, written to `reports/backtests/`. Read one `.md` report. Every number is net of spread, commission and slippage, and any data warnings are at the top.
7. Optional: `uv run desk backtest strategies/baselines/london_breakout.yaml --start 2023-01-01 --end 2023-12-31` to see a single year.

Expectations: classic baselines on EUR/USD after realistic costs are often flat or slightly negative. That is normal and useful, because they are the bar every new strategy must clear, not strategies to trade.

## M4 — Algorithmic desk + news engine

Design contract: [M4-DESIGN.md](M4-DESIGN.md). Three sequential phases: M4a (`m4a-intelligence`), M4b (`m4b-assessment`), M4c (`m4c-news-ui-alerts`). Test-first throughout.

### M4a — Intelligence context (`m4a-intelligence`)

- [x] Contract: design doc (`docs/M4-DESIGN.md`), project-scoped build-team plugin (`.agents/plugins/trading-desk-team/`) (pm)
- [x] **A. Scaffolding & migration** (backend): register `desk.intelligence` in `pyproject.toml` import-linter contracts, migration `0005_intelligence.sql`
- [x] **B. Intelligence domain** (desk-engineer): `NewsItem` + lexicon/currency classifier + dedupe; `CalendarEvent` + blackout & surprise scorer; `ShockAssessment` + shock detector; macro observations & scorers (`rate_differential`, `positioning`, `risk_mood`, `news_bias`, `IntelligenceSnapshot`)
- [x] **C. Ports, SQLite store & official adapters** (desk-engineer): `IntelligenceStore` / feed ports + SQLite adapter; Fed/ECB RSS adapter, FRED/ECB policy rates adapter, CFTC COT CSV parser, CSV/JSON calendar importer (all tested with offline recorded fixtures); `IntelligenceMarketEvents` adapter; `rate_series` builder for `carry_filter`
- [x] **D. Wiring & CLI** (backend): wire `IntelligenceMarketEvents` and `rate_differential` into CLI (`desk news fetch`, `desk news status`, `desk news import-calendar`) and backtest/replay entrypoints
- [x] QA, reviewer, and risk-officer sign-off for M4a (reviewer APPROVE, risk-officer APPROVE after test-first fixes)

### M4b — Assessment context (`m4b-assessment`)

- [x] **A. Confluence & 10 counter-case checks** (desk-engineer): `confluence.py`, `counter_case.py` (all 10 checks toggleable, default off), `desk_head.py`, `config/assessment.yaml` loader
- [x] **B. Ablation harness** (quant): measure each counter-case check against baselines on train split before enabling
- [x] **C. DeskLoop & replay wiring** (backend): optional `Assessor` port in `DeskLoop`, journaled bull/bear/vetoes
- [x] QA, reviewer, and risk-officer sign-off for M4b (risk-officer APPROVE, reviewer APPROVE after test-first fixes)

### M4c — Dashboard News page & Alerts (`m4c-news-ui-alerts`)

- [x] **A. AlertSink + Telegram adapter & Intelligence API** (backend / desk-engineer): `AlertSink` port, Telegram bot adapter, `/api/intelligence/*` endpoints + background refresh job
- [x] **B. Dashboard News page** (frontend): shock status cards, macro bias gauges, upcoming calendar blackouts, filterable headlines, Refresh & Import Calendar actions
- [x] QA, reviewer, and risk-officer sign-off for M4c (risk-officer APPROVE, reviewer APPROVE after test-first fixes)
- [ ] Owner demo + go/no-go for M5

### M4 demo (for the owner, about 15 minutes)

1. `make check` and `pnpm --dir dashboard run lint && pnpm --dir dashboard run typecheck && pnpm --dir dashboard run test && pnpm --dir dashboard run build` — all green (1682 Python tests, 32 dashboard tests, 4/4 import contracts).
2. `make dashboard` and open **News** (`/#/news`):
   - Press **Refresh feeds** (needs network) to pull Fed/ECB press releases, FRED USD/EUR policy rates, and CFTC COT positioning. Watch the job complete in Activity / Results.
   - Press **Import calendar** and upload or paste a CSV/JSON release schedule (e.g. an upcoming high-impact CPI/FOMC event). Verify the event appears in the Economic Calendar table with a **BLACKOUT** badge when inside your `config/risk.yaml` window.
   - Filter headlines by currency (`USD`, `EUR`) and severity (`elevated`, `severe`), and check the **Shock & Blackout** cards and **Macro Bias** gauges.
3. Optional (Telegram shock alerts): add `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` to `.env` when ready (`TelegramAlertSink.from_env()` picks them up automatically; never commit `.env`).
4. Optional (developer CLI verification):
   - `uv run desk strategy validate` and `uv run desk backtest strategies/baselines/daily_trend_carry.yaml --intelligence-db runtime/desk.db` — runs `daily_trend_carry` using stored policy rates.
   - `uv run desk replay strategies/baselines/london_breakout.yaml --start 2024-01-01 --end 2024-03-31 --intelligence-db runtime/desk.db --assessment-config config/assessment.yaml` — journals bull/bear cases and applies calendar blackouts & shock rules.

Not in M4 by design: all 10 counter-case checks start disabled in `config/assessment.yaml` until proven by ablation on your real historical data; live cTrader broker connection and unattended Linux deployment come in M5.

## M3c — Dashboard only

The owner runs one command, `make dashboard`, and does everything else by clicking. No CLI. Decisions (2026-12-20):
- Sign-in is disabled for now, behind a switch so it can be re-enabled later. Loopback binding and the Host/Origin checks stay.
- Clearing the kill switch is a dashboard button with a typed confirmation (CLEAR) and a reason, logged.
- DEMO → LIVE stays off the dashboard until M5.

- [x] Sign-in off by default (`--require-sign-in` re-enables it); no disabled controls or banner when it is off
- [x] Clear kill switch from System: typed CLEAR plus a reason, event and audit entry
- [x] Data page: stored range and bar count per timeframe, sources, gaps; Fetch data and Rebuild bars buttons
- [x] Every user-facing message points to a dashboard page, never a CLI command; README quick start is dashboard-first

## M3b — Control panel

Design contract: [M3B-DESIGN.md](M3B-DESIGN.md). The owner works mainly through the dashboard. Decisions: risk limits editable with safeguards; clearing the kill switch stays in the terminal; DEMO to LIVE is never a dashboard action. Branch `m3b-control-panel`, stacked on M3. One build agent at a time, on Sonnet. Test-first.

- [x] Contract (pm)
- [x] **A. API** (backend): session token and CSRF; job runner (data fetch, validate, backtest, replay) sharing its runners with the CLI; strategies listing; risk settings preview and save (ruamel round-trip, backup, audit log, typed confirmations, never-editable fields)
- [x] **B. Frontend** (frontend): Run, Jobs, Strategies and Settings → Risk pages; session handling; auto-refresh
- [x] One review (risk-officer): APPROVE; quick follow-ups done test-first (one risk save at a time, booleans refused as numbers, no access log and no Referer for the token URL)
- [ ] Owner demo + go/no-go for M4

### M3b demo (all in the browser)

1. `make dashboard`. The browser opens, already signed in.
2. **Settings → Risk:** set the leverage cap to 30, Preview (shown in red as a risk increase), type INCREASE RISK, Save. Note the backup path and the audit entry.
3. **Run → Fetch data:** EURUSD, 2024-01-01 to 2024-03-31. Watch it on **Jobs**.
4. **Strategies:** press *Validate all*, then *Replay* on london_breakout (2024-01-01 to 2024-03-31). On **Jobs**, press *Open run* when it finishes.
5. Look through Overview, Decisions and Journal for that replay.
6. **Run → Backtest:** all baselines. Read the results on **Jobs**.

Not in the dashboard by design: clearing the kill switch (`desk kill --clear` in a terminal) and switching to live (edit `account_mode` by hand).
Known: the compose setup mounts `config/` read-only, so risk edits work from `make dashboard` on the Mac, not from inside the container. This is to be decided with M5's deployment.

## M3 — Dashboard v1

Design contract: [M3-DESIGN.md](M3-DESIGN.md). Branch `m3-dashboard`, stacked on M2 until PR #2 merges. One build agent at a time, on Sonnet. Test-first.

- [x] Contracts: design doc, migration 0004 (equity marks) (pm)
- [x] **A. API** (backend): equity marks written by the desk loop; read models; FastAPI app with every endpoint; run selection; the kill-switch engage endpoint; `desk dashboard`; OpenAPI export
- [x] **B. Frontend** (frontend): React, TypeScript and Vite app with the four pages, types generated from the OpenAPI schema, Vitest tests, build served by the API; CI job for the dashboard
- [x] One review: one blocker fixed test-first (the dashboard used a hard-coded kill flag instead of the policy's); risk-officer APPROVE
- [ ] Owner demo + go/no-go for M4

### M3 demo (for the owner, about 10 minutes)

1. Create a run to look at: `uv run desk replay strategies/baselines/london_breakout.yaml --start 2024-01-01 --end 2024-03-31`. This needs M1 data and the leverage cap in `config/risk.yaml`; without the cap you will only see blocked decisions.
2. `make dashboard` and open http://127.0.0.1:8765. Pick the replay in the run selector.
3. **Overview:** equity curve with drawdown, the three limit gauges, the DEMO badge.
4. **Decisions:** filter by outcome; open one to see its verdict, reasons, order and chart.
5. **Journal:** pick a trade and check the entry and exit markers and the stop line.
6. **System:** the limits and the leverage cap. Press **Engage kill switch** (on the replay run): the red banner appears. Clear it from a terminal; the dashboard can't.

Known limits (M3): P&L is shown per account, not per position (no stored prices yet); positions show the stop as sent, and later tightenings appear in Events. URLs use `/#/` routes.

## M2 — Risk + execution + journal

Design contract: [M2-DESIGN.md](M2-DESIGN.md). Branch `m2-risk-execution-journal`. Test-first throughout.

- [x] Contracts: design doc, `operations` context, migration 0002 (risk books, order intents, account-scoped events), optional `leverage.max_leverage` in the policy (unset means no trading), agents denied `desk kill --clear` (pm)
- [x] **A. Risk** (backend): `RiskBook`, `evaluate` (all checks, Decimal sizing, per-currency exposure), `MarketEvents` port with a no-events adapter, SQLite risk-book repository, kill switch adapter (flag file plus events), `desk kill` CLI module
- [x] **B. Execution** (backend): `OrderIntent`, SQLite intent repository, `Executor` (verify and tighten the stop after the fill, close if the stop is missing, reconcile), Broker `order_status`, close-at-market for levels already through the market
- [x] **C. Session** (quant): `StrategySession` extracted from the engine, with no behaviour change to backtests; `end_of_data` slippage; holidays; risk ceiling on every backtest entry point
- [x] **D. Operations** (after A to C): `DeskLoop`, `Replay`, `desk replay`, the parity test against the backtest, backtest loss-limit simulation, engine sizing through the risk domain
- [x] Combined risk review: two blockers fixed test-first (resumed orders are re-evaluated; the drawdown is checked at every close); risk-officer APPROVE
- [ ] Owner demo + go/no-go for M3

### M2 demo (for the owner, about 15 minutes)

0. Add the leverage cap to `config/risk.yaml` (only you can). Until then every trade is refused:
   ```yaml
   leverage:
     max_leverage: 30
   ```
1. `make check`: green (1237 tests).
2. `uv run desk check`: shows the leverage cap you set.
3. `uv run desk kill --reason "demo"`, then `uv run desk kill --status` shows ENGAGED. `uv run desk kill --clear` asks you to type CLEAR; type it to clear the switch.
4. With M1 data fetched: `uv run desk replay strategies/baselines/london_breakout.yaml --start 2024-01-01 --end 2024-03-31`. Read the summary: trades, P&L, decisions by outcome (taken or blocked, and why), and events.
5. Optional: open `runtime/replays/<id>.db` in a SQLite viewer to see the `decisions`, `order_intents`, `fills` and `events` tables.
6. Compare with `uv run desk backtest strategies/baselines/london_breakout.yaml --start 2024-01-01 --end 2024-03-31`. Trades should match the replay closely.

## M1 — notes carried from M0

- Market history goes in Parquet files under `data/`, not SQLite. SQLite holds desk state only.
- Paper broker gaps to close before M2 replays rely on it: margin and stop-out, swap/financing, stale-quote refusal.

## M2 — carried from the M0 reviews

- Sizing in `Decimal`: `units <= floor(full_units * size_multiplier)` and never above `max_risk_pct` of equity; test that size never grows from strategy → desk → risk.
- The order's stop must equal or be tighter than the signal's stop.
- Order intent table: record the client_id before sending; outcome `rejected_by_broker`; reconcile `OrderStatusUnknown` via `position_for_client` and `fills_since`.
- Risk state tables (day-start/week-start equity, peak equity) that survive restarts; startup reconciliation from the broker.
- `desk kill` CLI; domain events (`OrderFilled`, `StopLossHit`, `LossLimitBreached`, `KillSwitchEngaged`).
- Risk manager rules not yet built: reject pairs outside `allowed_pairs`; check the kill switch before every order and at startup; sum per-currency exposure across open positions; refuse orders on stale quotes; apply news blackout and shock rules.
- Order status on the Broker port: `position_for_client` can't tell "never accepted" from "accepted and closed"; reconcile via `fills_since` by client_id or add an order-status query, so a caller never resends under a new client_id.
- The replay runner creates a fresh paper `account_id` per run (fill ids restart at F1; reuse raises `JournalConflict`).
- `DESK_ROOT` must be absolute (reject relative values at startup).
- From the M1 reviews:
  - Live sizing reads `RiskPolicy` (risk_pct and max_risk_pct, from equity rather than balance) in `Decimal`, with the same leverage cap and minimum stop distance as backtests.
  - The live loop uses a fixed, long warm-up history, plus a parity test showing that live signals and stops equal the backtest's on the same bars (EMA and Wilder indicators are seeded from the start of the window).
  - A stop proposal that is already through the market closes at market instead of being sent to the broker.
  - Backtests simulate the daily and weekly loss limits and the 10% drawdown kill switch; the report flags breaches and shows intrabar drawdown.
- From the M1 re-audit:
  - Every backtest entry point (not only the CLI) applies the risk-policy ceiling.
  - Partly missing days and known holidays are handled in the data warning.
  - The broker's own minimum stop distance is checked against the bid (long) or ask (short), not the fill.
  - `end_of_data` exits take slippage.
- M5: cTrader market orders take relative stops, so verify the stop after each fill with a slippage tolerance and close at once if it is missing.

## M5 — carried from the M2 review

- Check the realised risk after each fill: with a fixed-level stop and large entry slippage, risk at stop can exceed the budget. Close or reduce the position when it does.
- `order_status == "never_seen"` must not mark an in-flight cTrader order as rejected straight away. Add a grace period and retries before concluding.
- A restart after a missed 17:00 New York roll resets the day-start equity at restart, so losses taken while the desk was down get a fresh daily budget. Reconstruct the day-start equity from the broker's history instead.

- From the M3 review:
  - The dashboard refreshes the overview, kill-switch banner and gauges every few seconds; today it loads them once.
  - Decide where the dashboard runs next to the dockerised desk, so only one side opens `desk.db`. Engaging writes to it.
  - Open positions should show the current tightened stop, drop positions already closed by a fill, and add per-position unrealised P&L (this needs stored quotes).
  - When the risk policy can't be read, the gauges should say so instead of "No limit data yet".
  - Allow engaging the desk's kill switch from the dashboard even before `desk.db` exists.
  - Format bar prices with the instrument's digits; JPY pairs need 3.

## M6 — carried from the M1 reviews

- A permanent "random data must lose" test: every baseline on pure random walks has no significant positive expectancy after costs.
- Stress tests with wider stop slippage at news and rollover, and a commission model per USD notional where the broker charges that way.
- The Sharpe ratio annualised on actual trading days per year.

## Owner checklist (open questions from the plan)

- [ ] Pick a broker that offers cTrader (ideally MT5 too): regulated (FCA, CySEC or ASIC), checked against Nigeria's SEC, good EUR/USD spreads, smooth deposits and withdrawals from Nigeria, automated trading allowed.
- [ ] Register the cTrader Open API app a week before M5 (approval can take up to ~48h); choose a small Linux server for later.
- [ ] Choose news and calendar sources whose terms allow automated access.
- [ ] Choose the alert channel for shock alerts (Telegram or email).
- [ ] Confirm the risk numbers in `config/risk.yaml`, especially the lines marked OWNER-TODO.
- [ ] Start collecting strategies in `strategies/inbox/` with `strategies/PROMPT.md`.
