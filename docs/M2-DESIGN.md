# M2 design: risk manager, execution, journal, replay

M2 turns M1's research tools into a desk that trades simulated money end to end. It covers the risk manager, order execution with stop verification, the journal of every decision, the kill switch, and a replay that runs the live loop over history. No real or demo broker is involved until M5.

**Done when:**
- `desk replay` runs a strategy over history through the full pipeline.
- Every order passes the risk manager.
- The journal explains every decision.
- The kill switch stops new orders.
- Replay and backtest agree on the same bars.
- `risk-officer` approves.

## Parity: one per-bar decision path

`StrategySession` (`strategies/domain/session.py`) is the single place that turns closed bars into trade decisions. The backtest engine and the live/replay loop both call it; neither keeps its own copy of entry, exit or stop logic.

- `on_bar_close(bars, position)` takes a validated bar frame ending at the bar that just closed, plus the strategy's open position if it has one. It returns a `BarDecision`:
  - `close` (+ reason): exit at the next open at market
  - `stop`: the tightened stop to apply from the next bar (never wider)
  - `target`: the limit level to use from the next bar
  - `entry`: an entry intent (side, signal time, `stop_for(fill_price)`, optional take profit), or a skip with its reason (`in_position`, `both_directions`, `invalid_stop`, …)
- **Warm-up:** the session needs at least `warmup_bars` of history, derived from the blocks' longest lookback times 3 for EMA/Wilder convergence. With less history it makes no decisions.
- **Entry stops.** A stop rule needs the fill price, which is unknown until the fill. Execution sends the order with a stop computed from the expected price (ask for buys, bid for sells). After the fill it moves the stop to the tighter of the broker's stop and `stop_for(fill)`, never wider. Sizing uses the expected stop distance.
- **Parity test:** replaying a strategy through the paper broker gives the same entry times, sides and exit reasons as the backtest on the same bars, with P&L within a small tolerance caused by intrabar paths. Sizes are checked by recomputing `size_position` for each side's own account: the engine's units must match to the unit; the replay's within one unit step (its stop comes from the quote at the close, tick-rounded, the engine's from the next open's fill). Loss limits have two further checks. A pure test feeds one scripted equity path to research's `LossLimitGuard` and to `RiskBook` + `evaluate` (exact ties at each threshold, day, week and DST roll-overs) and requires the same block decisions. An end-to-end case on synthetic bars has a gap loss overshoot the daily limit by a wide margin, so that no decision depends on a near tie.

## Risk manager (`risk`)

`evaluate(proposal, policy, book, account, positions, quotes, now, events) -> RiskVerdict` is pure domain code using `Decimal` throughout. The checks run in this order; the first failure rejects, with its reason:

1. **Kill switch:** engaged means reject.
2. **Leverage cap:** if `policy.leverage.max_leverage` is unset, reject with "owner has not set a leverage cap".
3. **Pair:** not in `allowed_pairs` means reject.
4. **Stale quote:** the quote older than `max_quote_age` (30 s by default) or missing means reject.
5. **Loss limits** (from the `RiskBook`):
   - Equity at or below the day-start equity minus `daily_pct` rejects until the next FX trade date.
   - The same for the week (a week starts Sunday 17:00 New York).
   - Equity at or below the peak minus `max_drawdown_pct` **engages the kill switch** and rejects.
6. **Open trades:** `max_open_trades` reached means reject.
7. **News:** a news blackout or a severe shock on either currency rejects; an elevated shock multiplies size by `shock.elevated_size_multiplier`. The `MarketEvents` port supplies these; M2's adapter always reports none, and M4 provides real data.
8. **Size:**
   - `units = floor(equity × risk_pct/100 × size_multiplier × shock_multiplier / stop_out_loss_per_unit)` to the unit step.
   - The stop-out loss per unit covers stop distance, stop slippage and round-trip commission, converted to the account currency.
   - Units are capped so notional ≤ `max_leverage × equity`.
   - Below `min_units`, or a stop closer than `min_stop_pips`, means reject.
9. **Per-currency exposure:** open risk at stop, summed per currency across all open positions plus this trade, must stay within `max_risk_per_currency_pct`. Units are reduced to fit, or the trade is rejected if that takes it below `min_units`.

The verdict records every reason. Sizing lives in `risk/domain/sizing.py` (Decimal); the research engine calls that same function (`size_position`, converting floats to Decimal at its boundary) and keeps no copy, so backtests and the live desk size alike.

**`RiskBook` aggregate** (per account): trade date, day-start equity, week-start date and equity, peak equity, and the last update. `update(account_state, now)` rolls day and week boundaries on the 17:00 New York trade date and raises the peak. It is persisted after every update, so limits survive restarts. On restart without a book, a new one starts from current equity; that conservative case is noted in the journal.

**Kill switch:**
- **Source of truth:** the flag file `runtime/KILL`, plus an `events` row whenever it changes.
- **Engaging:** by `desk kill [--reason]`, by the drawdown limit, or (from M3) by the dashboard.
- **Effect:** while engaged, no new orders; open positions keep their stops.
- **Drawdown:** checked at every bar close, not only when a trade is proposed, so a drawdown that recovers before the next signal still leaves the switch engaged. The backtest's `LossLimitGuard` engages at the same close, so the two agree.
- **Flattening:** closing open positions is a separate, explicit `desk kill --flatten`.
- **Clearing:** only the owner clears it, with `desk kill --clear` and an interactive typed confirmation. Agents are denied that command in `.claude/settings.json`.

## Execution (`trading`)

- **Order intents.** An `OrderIntent` is saved *before* sending (status `pending`). Status moves to `filled`, `rejected_by_broker` or `unknown`, and finally `closed`. Table: `order_intents` (migration 0002).
- **Executor.** `execute(intent)`:
  1. place the market order with its stop;
  2. on success, verify that the position has a stop, then tighten it to `stop_for(fill)`;
  3. if the stop is missing, close the position at once and record why;
  4. `OrderRejected` sets `rejected_by_broker`, and `OrderStatusUnknown` sets `unknown`.
- **Reconciliation:** at startup and after `unknown`, use `position_for_client(client_id)` and `fills_since`. The Broker port gains `order_status(client_id) -> "never_seen" | "open" | "closed"`, so "never accepted" and "accepted then closed" are no longer ambiguous. Never resend under a new client_id.
- **Stop or target through the market:** a stop or target proposal already through the market closes the position at market instead of being sent.
- **Client ids are deterministic:** `{account_id}:{strategy}:{signal_time}:{side}`, so a replay or restart can't double-send.

## Journal (`journal`)

- **Decision:** one per signal (signal, assessment, risk verdict, order client id), using the existing `Decision` and `SqliteJournal`.
- **Assessment in M2:** a pass-through with multiplier 1 and no reasons; M4 fills in the bull and bear cases.
- **Order outcomes:** live in `order_intents`.
- **Fills:** recorded per account.
- **Events:** `kill_switch_engaged`, `kill_switch_cleared`, `loss_limit_hit`, `resume_blocked`, `stop_tightened`, `stop_missing_closed`, `reconciled` and `book_started`, each with `account_id`.

## Operations (new context, `operations`)

This context runs the desk; it sits above every other context except `entrypoints`.

- **`DeskLoop.on_bar_close(time)`** for each configured strategy and pair, in this order:
  1. reconcile, then refresh account, positions and the risk book; if the drawdown limit is hit at this close, signal or not, engage the kill switch and record `loss_limit_hit` (once, not every bar);
  3. manage the open position through `StrategySession` and the executor;
  4. for an entry intent, build the `Signal`, the pass-through assessment, `evaluate`, journal the `Decision`, then execute if approved. The kill switch is enforced inside `evaluate`, for entries only; managing open positions continues while it is engaged.
- **Resuming a crashed bar:** a decision journaled as approved whose order intent was never saved is not blindly resent. The loop runs `evaluate` again against the current state (kill switch, quote, book, positions, limits) and sizes from the current quote. If it now rejects, nothing is sent, the original decision stays as journaled, and a `resume_blocked` event records the reasons.
- **Every iteration is idempotent:** re-running the same bar changes nothing.
- **`Replay`** feeds stored history through the `PaperBroker`:
  - M1 bars become quotes in the order open, low, high, close when close ≥ open, else open, high, low, close;
  - `DeskLoop.on_bar_close` is called at each strategy-timeframe close;
  - the clock is data time.
- **CLI:**
  - `desk replay SPEC.yaml --start --end [--account-id]` prints a summary and writes to a replay database under `runtime/replays/` (never `runtime/desk.db`).
  - `desk kill [--reason] | --status | --flatten | --clear`.

## Backtest updates (`research`)

- **Loss limits (done):** the engine simulates the daily and weekly limits and the drawdown kill switch with `RiskBook`, marked at each bar close as the live loop does. A daily or weekly hit blocks new entries until the next trade date or week (skip `daily_limit` / `weekly_limit`); a drawdown hit blocks all new entries for the rest of the run (skip `kill_switch`). Open positions keep their stops. `BacktestResult.breaches`, the markdown and JSON reports and a one-line CLI warning flag each breach with its time and equity. Details in docs/M1-DESIGN.md, "Loss limits in backtests".
- **One sizing formula (done):** the engine sizes through `risk.domain.sizing.size_position`; research's float formula is gone.
- **Risk ceiling:** every entry point applies it, not only the CLI.
- **`end_of_data` exits** take slippage.
- **Holidays:** 25 December and 1 January are not reported as missing days.

## Owner inputs

- **Leverage cap:** add `leverage: {max_leverage: <n>}` to `config/risk.yaml`. Until then, every trade is refused.
- **`OWNER-TODO` values:** confirm the per-currency cap, `max_open_trades` and the news blackout window.
