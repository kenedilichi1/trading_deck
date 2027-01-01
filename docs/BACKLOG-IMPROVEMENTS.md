# Improvement Backlog & Next Actions

A prioritized checklist capturing everything discussed during M5 preparation so we can pick items off one at a time.

Tags:
- **[No broker needed]** — can be built and tested right now on stored Parquet history and replays.
- **[Needs cTrader approval]** — waits on Spotware Open API approval and demo credentials in `.env`.
- **[Owner action]** — requires the owner to act outside code.

---

## 1. Waiting on Owner / External (M5 Demo Go-Live)

- [ ] **[Owner action]** Wait for Spotware Open API app approval (`Client ID` & `Client Secret`).
- [ ] **[Owner action]** Open a **cTrader Demo** account with a regulated broker (e.g. Pepperstone, IC Markets, FxPro, FP Markets) linked to the same cTID; note the numeric demo account ID.
- [ ] **[Owner action]** Confirm `config/risk.yaml` limits and ensure `leverage.max_leverage` is set; optionally add `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` to `.env`.
- [ ] **[Owner action]** Populate `.env` and bootstrap OAuth tokens following [RUNBOOK-M5.md](RUNBOOK-M5.md).
- [ ] **[Owner action]** Run the M4 demo (`make dashboard` → **News** → **Refresh feeds** and **Import calendar**).
- [ ] **[Owner action]** Fetch/import full EUR/USD historical data if not yet downloaded.
- [ ] **[Needs cTrader approval]** Build `sdk_transport.py` using the official `ctrader-open-api` Python SDK (TCP/SSL to `demo.ctraderapi.com:5035`, OAuth/account auth, token refresh, quotes, orders, SL/TP amend, deals).
- [ ] **[Needs cTrader approval]** Wire `LiveRunner` + `CTraderBroker` + `IntelligenceMarketEvents` + `Assessor` + `AlertSink` into [cli/live.py](file:///Users/kabuto/web_workspace/trading_desk/src/desk/entrypoints/cli/live.py) (replacing the pre-SDK exit code 2).
- [ ] **[Needs cTrader approval]** Decide deployment topology so only **one** side opens `runtime/desk.db` (Mac vs Linux VPS, Docker Compose restart policy, daily SQLite backups).
- [ ] **[Needs cTrader approval]** Complete the 2-week unattended demo soak checklist in [RUNBOOK-M5.md](RUNBOOK-M5.md).

---

## 2. Trading Chart Optimization & Flexibility (`dashboard/src/components/CandleChart.tsx`)

- [x] **[No broker needed]** **Split chart lifecycle from data updates:** Create the `lightweight-charts` instance once; update `bars`, `markers`, and `lines` in separate effects so zoom and scroll position are never wiped on update.
- [x] **[No broker needed]** **Responsive resizing:** Replace hardcoded `height: 380` with a `ResizeObserver` and add a fullscreen/expand toggle.
- [x] **[No broker needed]** **Proper `priceFormat`:** Pass instrument `precision` / `minMove` (5 digits / `0.00001` for EUR/USD, 3 digits / `0.001` for JPY pairs).
- [x] **[No broker needed]** **Full theme sync:** Update candle series `upColor` / `downColor` / wick colors inside `onThemeChange` (not just `chartOptions()`).
- [x] **[No broker needed]** **Interactive OHLC & indicator legend:** Floating crosshair readout showing `O / H / L / C`, spread, bar time (UTC/local), and active indicator values.
- [ ] **[No broker needed]** **Incremental updates & lazy loading:** Support `series.update(bar)` for live/replay ticks and `subscribeVisibleLogicalRangeChange` with cursor-based pagination (`before=<ts>&limit=500`) for scrolling left into older history.
- [x] **[No broker needed]** **Timeframe switcher:** `M5 / M15 / H1 / H4 / D1` selector right above the chart.
- [ ] **[No broker needed]** **Trade anatomy overlays:** Trailing stop-loss **step line** (showing tightenings over time), entry→exit lines, and shaded risk/reward boxes.
- [ ] **[No broker needed]** **News blackout & shock markers:** Overlay M4 calendar blackouts and shock windows directly on the chart timeline.

---

## 3. Strategy-Aware Charts (See What Every Strategy Measures)

- [x] **[No broker needed]** **Backend overlay builder:** Pure Python module that inspects any `StrategySpec` and returns `{ bars, overlays, subpanes, zones, markers }` using the **same indicator code** the engine trades on (no duplicate math in JS, strictly point-in-time).
- [x] **[No broker needed]** **Support all 5 baseline visuals automatically:**
  - `london_breakout` (M15): shaded 00:00–07:00 Asian range box, ±2 pip breakout triggers, 07:00–10:00 entry window, opposite-channel stop, 1.5R target, 16:00 session-end marker, spread strip vs 1.5 pip max.
  - `ema_crossover` (H4): EMA 20, EMA 50, SMA 200 trend filter, crossover markers, 2× ATR stop, ATR(14) sub-pane.
  - `bollinger_reversion` (H1): Bollinger Bands (20, 2.0) upper/middle/lower, 1.5× ATR stop, ADX(14) sub-pane with dashed 20 threshold highlighting ranging zones.
  - `turtle_breakout` (D1): 20-day Donchian entry channel, 10-day trailing exit channel, 2× ATR(20) stop, ATR(20) sub-pane.
  - `daily_trend_carry` (D1): SMA 200 trend line, 3× ATR stop, 4× ATR trailing stop step line, rate-differential sub-pane shaded where carry > 0.0%.
- [x] **[No broker needed]** **Skipped-signal markers:** Show *why* a strategy or desk head didn't enter (e.g., spread too wide, ADX trending, news blackout).
- [ ] **[No broker needed]** **Wire to Strategies page:** Add a **View chart** panel for every strategy (including new ones placed in `strategies/inbox/`) on stored EUR/USD history and replays.

---

## 4. Multi-Strategy Day Review & Overlap Policies

- [x] **[No broker needed]** **Multi-Strategy Day Review view:** Pick any date (e.g. `2024-03-15`), run all strategies independently on that day, and show a side-by-side table of each strategy's entry/stop/target, Desk Head bull/bear case + counter-case vetoes + `size_multiplier`, Risk Manager verdict (units or rejection reason), and replay outcome.
- [x] **[No broker needed]** **Overlap & conflict flags:** Highlight when multiple strategies fire the same direction (shared `max_open_trades` & `max_risk_per_currency_pct`) or opposite directions (potential hedge paying double spread/commission).
- [ ] **[No broker needed]** **Opposing-signal policy:** Decide explicitly whether opposite signals on the same pair should be blocked, allowed independently, or reduced in size.
- [ ] **[No broker needed]** **Signal priority / ranking:** Avoid arbitrary first-come-first-served budget exhaustion when multiple strategies fire at the same timestamp.
- [ ] **[No broker needed]** **Correlation-aware sizing (M7):** Cap combined risk across correlated pairs (e.g., EUR/USD + GBP/USD) and multiple trend strategies on the same pair (Rule 4: only reduce, never enlarge).

---

## 5. Quant Research & Edge Validation (M6)

- [ ] **[No broker needed]** **Real-data baseline & ablation runs:** Measure each of the 10 counter-case checks (currently all off in `config/assessment.yaml`) on real EUR/USD history before enabling any.
- [ ] **[No broker needed]** **Walk-forward optimization + parameter stability:** Rolling/anchored walk-forward tuning with sensitivity heatmaps (look for flat plateaus, not sharp spikes).
- [ ] **[No broker needed]** **Stress & Monte Carlo tests:** 2×–3× wider spreads/slippage around news and rollover, shuffled trade order, worst-case drawdown percentiles.
- [ ] **[No broker needed]** **Regime breakdown:** Performance split by trending vs ranging, low vs high volatility, and London vs NY session.
- [ ] **[No broker needed]** **Permanent random-walk sanity test:** Automated test proving baselines lose slightly after realistic costs on pure random walks.
- [ ] **[No broker needed]** **Commission & Sharpe refinements:** Per-USD notional commission option and Sharpe annualised on actual trading days per year.

---

## 6. Execution, Intelligence & Operations Hardening

- [x] **[No broker needed]** **Minor M5b advisory cleanups:**
  - Reuse `desk.market_data.domain.calendar.session_open` inside `LiveRunner` instead of duplicating `_roll_boundary_utc`.
  - Re-check `kill_switch()` in `LiveRunner` between `reconcile()` and `on_tick()`.
  - Tighten `CTraderBroker.symbol_spec()` timeout handling (map to `OrderRejected` since no order was sent) and reject malformed `step_volume_cents <= 0`.
- [x] **[No broker needed]** **Heartbeat / dead-man's alert:** Send a Telegram alert if the desk crashes, disconnects, or misses heartbeats (not just on market shocks). *(LiveRunner `on_heartbeat` hook added; wire to `AlertSink` once `sdk_transport.py` lands.)*
- [x] **[No broker needed]** **Config version stamps in the journal:** Hash `config/risk.yaml`, `config/assessment.yaml`, and the strategy YAML on every journaled decision for 100% reproducibility. *(`config_hash.py` helper added.)*
- [ ] **[No broker needed]** **Automated calendar & rate refresh:** Reduce reliance on manual CSV/JSON calendar uploads using official free release schedules (Fed, BLS, ECB, Eurostat).
- [ ] **[Needs cTrader approval]** **Slippage & spread drift report:** Compare expected price vs actual demo fill price and feed real broker spread/commission/slippage/swap back into the backtester.
- [ ] **[Needs cTrader approval]** **Stored broker quotes:** Enable per-position unrealised P&L and tightened-stop history on the dashboard.
- [x] **[No broker needed]** **Position ownership per strategy (crypto).** Done in M10 follow-up: one owner per open position (docs/M10-CRYPTO-AUTOPILOT.md §6).
- [ ] **[No broker needed]** **Check every open testnet position's stop, not only the ones a lane touches.**
  - The run step fails closed on a skipped position without a stop. But nothing checks a futures position on a symbol no running testnet strategy lists (e.g. SOLUSDT), or any position while the testnet desk is stopped.
  - An owned position whose exchange stop is later cancelled by hand is managed with no stop. `crypto_range_1h` has no trailing rule, so it can hold such a position with no stop for up to ~24 bars.
  - **Fix:** testnet Start, and each autopilot tick, checks every open `linear` position with `has_loss_side_stop` and refuses or halts when one fails.
  - Until then, the dashboard's `stop_loss_verified=false` is the only signal (risk-officer notes, M10 follow-up).
- [ ] **[No broker needed]** **Spot paper state written from polled dashboard views.**
  - `/api/crypto/paper` and `/api/crypto/deposits` call `SpotPaperBroker.snapshot()`, which saves `runtime/spot_paper_state.json` when it records a new peak equity, with no file lock.
  - A poll that lands while the spot runner saves a fill can overwrite the runner's new position or close.
  - The risk limits read that peak, so this needs care.
  - **Fix:** move the peak write into the runner, or lock saves. The ledger already uses the read-only `read_snapshot()` (risk-officer note, Phase 3 Slice 1).
- [ ] **[No broker needed]** **Drawdown throttling:** Gradually lower `size_multiplier` inside drawdown bands before hitting the hard 10% kill switch (Rule 4 compliant).

---

## 7. Refactoring for Maintainability & Scalability

Behaviour-preserving refactors: the suite stays green, with no new features mixed in. Start after the M10 autopilot PR merges (it touches `routes/crypto.py` and `app.py`). Ship them in PRs of 2–3 items: 1+2, then 3–6, then 7–9.

**Priority 1: structural**
- [ ] **[No broker needed]** **Move crypto trading logic out of the job runner.**
  - [runner.py](../src/desk/entrypoints/api/jobs/runner.py) is 2,579 lines. `_crypto_run_step_inner` (~900 lines) and `_crypto_run_step_spot_paper` (~745 lines) hold position management, stop tightening, the fee/R:R gate, the risk call and journaling. That is use-case logic in `entrypoints/`, where import-linter can't guard it.
  - Both paths repeat the same pipeline: kill check → mark → manage position → signal → gate → risk → execute → journal.
  - **Fix:** move it into `operations/application/` as futures-cycle and spot-paper-cycle use cases that share those steps, next to `CryptoExecutor` and `CryptoLiveRunner`. This also shrinks what the risk-officer must audit.
- [ ] **[No broker needed]** **Split `DeskJobRunner` by job family** (forex data/research, intelligence, crypto).
  - Its constructor takes ~20 parameters and it dispatches 13 job kinds in one `match`.
  - **Fix:** one handler per family, looked up by job kind. Split [jobs/models.py](../src/desk/entrypoints/api/jobs/models.py) (528 lines) the same way.
- [ ] **[No broker needed]** **Split [routes/crypto.py](../src/desk/entrypoints/api/routes/crypto.py)** (1,899 lines, 38 inline response models) into `routes/crypto/`: `market.py` (status, bars, market map, stream, funding), `execution.py` (account, positions, preflight, run step), `paper.py` (paper desk, deposits, spot rules) and `views.py` (response models).
- [ ] **[No broker needed]** **One home for the kill-switch endpoints.**
  - `/api/kill-switch` is in [app.py](../src/desk/entrypoints/api/app.py), while the forex, crypto and global switches are in `routes/crypto.py`.
  - `_append_audit` and the kill-switch request models are copied in both files.
  - **Fix:** a single `routes/kill_switches.py`.
- [ ] **[No broker needed]** **One Gate.io testnet broker helper.**
  - Reading `GATE_TESTNET_API_KEY`/`SECRET` and building the broker is copy-pasted 4 times in `routes/crypto.py` and once in the runner.
  - **Fix:** one helper that returns a broker or a typed "not configured" error. The preflight part was already extracted in M10 (`run_gateio_testnet_preflight`).
- [ ] **[No broker needed]** **Make `app.py` wiring-only** (579 lines): move the inline run, data, session and kill-switch route groups into `routes/` modules.

**Priority 2: duplication that will drift**
- [ ] **[No broker needed]** **Shared crypto metrics.**
  - `_max_drawdown_pct` is copied in `crypto_backtest.py`, `funding_capture.py` and `crypto_validation.py`; `_cagr_pct` is copied in two of them.
  - **Fix:** one metrics module in `research/domain/`, alongside the existing forex `metrics.py`.
- [ ] **[No broker needed]** **One `useJob(jobId)` dashboard hook.**
  - Job polling is copied in `CryptoBacktestCard`, `CryptoRunStepCard` and `FundingPanel`, each with its own 60 × 500 ms limit.
  - So a job longer than 30 s looks like a timeout on screen while it keeps running on the server.
  - **Fix:** one hook that polls until the job reaches a terminal status.
- [ ] **[No broker needed]** **One source for crypto symbols.** The backend has `CRYPTO_INSTRUMENTS`, `CryptoBacktestCard` hard-codes `PERP_SYMBOLS`/`ALL_CRYPTO_SYMBOLS`, and the autopilot lanes list them again. Adding a pair is an owner decision and should mean one edit; the dashboard should read the list from the generated API types.
- [ ] **[Owner action]** **Dashboard data fetching.**
  - Cards refresh each other through a drilled `refreshKey` prop, and 18 files fetch in `useEffect` with their own timers.
  - Options: a small shared polling/refresh hook, or TanStack Query. Adding a library is the owner's call.

**Priority 3: oversized files**
- [ ] **[No broker needed]** `tests/entrypoints/api/routes/test_crypto.py` (5,487 lines): mirror the routes split, shared fixtures in `conftest.py`.
- [ ] **[No broker needed]** `CryptoBacktestCard.tsx` (931 lines, 17 `useState`): split into its three tools (backtest, funding capture, validate) plus hooks.
- [ ] **[No broker needed]** `gateio_broker.py` (1,031 lines): HTTP/signing client, orders, account/permissions. `gateio_public.py` (821 lines): bars, funding, spot rules.
- [ ] **[No broker needed]** `CryptoMicroPaperCard.tsx` (705 lines) into sections plus a hook; `Shell.tsx` (476 lines): badges, sign-in banner and theme button into their own components.

---

## 8. Paused by the owner (2027-01-01): remaining items from "build everything"

Items 1–4 are merged: the owner config and deny rules (#76), network outages and alerts (#77), risk hardening (#78) and research honesty. The owner asked to stop after item 4. Resume in this order when the owner gives the go:

- [ ] **5. Control strategy (Phase 3 Slice 4).** Random entries with the same stops, exits and size as the real strategies, testnet only, as a baseline every strategy must beat. About 1.5–2 h.
- [ ] **6. New strategy candidates (Slice 6)**, through validator → backtest → walk-forward → stress → beat the baseline:
  - 15-minute candidates;
  - a range grid with a hard stop (spot paper first);
  - a funding/crowding reversal;
  - a 5-minute experiment on testnet futures only (needs M5 timeframe support; fees make it spot-unfriendly);
  - filter attribution: scoring what strategy filters block (needs a runner change).

  About 5–8 h, in 2–3 PRs.
- [ ] **7. Limit-order (maker) entries (Slice 5).** Off by default, with fill-rate tracking. Confirm Gate's maker fee for the owner's tier first. Needs risk-officer sign-off. About 2–3 h.
- [ ] **8. Spot paper state written from polled dashboard views** (see section 6). About 1 h.
- [ ] **9. The refactoring list** (section 7), starting with moving the ~3,000-line crypto runner into operations use cases. Several PRs, about 1–2 days.

**Smaller leftovers:**
- A backtest job run twice within the same second fails with "report already exists".
- The broker matches positions by contract and side; an order lookup by client text is unconfirmed against Gate's API.
- The Research Lab page has no validation output view, so look-ahead and warm-up results show on the strategy cards and the crypto validate result only.

## Notes & Recommended Order While Waiting for Approval

1. **Upgraded `CandleChart.tsx`** (Section 2: lifecycle split, `ResizeObserver`, `priceFormat`, theme sync, OHLC legend).
2. **Strategy-aware chart overlay builder** (Section 3: all 5 baselines viewable from the Strategies page).
3. **Multi-Strategy Day Review** (Section 4: side-by-side daily comparison with Desk Head bull/bear + Risk verdicts + conflict flags).
4. **M5b minor cleanups + journal config hashes + heartbeat alert** (Section 6).
5. **M6 walk-forward, stress tests, regime breakdown, and ablation on real EUR/USD history** (Section 5).
