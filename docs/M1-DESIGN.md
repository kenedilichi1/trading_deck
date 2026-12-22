# M1 design: data, building blocks, backtests

The contract the M1 work is built against. If code and this document disagree, fix one of them in the same change.

Decisions taken with the owner: price history comes from **Dukascopy** (free bid and ask minute candles), and backtests use **our own bar-by-bar engine**, not vectorbt, so the same block code runs in backtest, replay and live. Indicators are our own numpy/pandas code, checked against TA-Lib in tests (TA-Lib is a dev dependency only).

## Bar frame (`market_data/domain/bars.py`, done)

A pandas DataFrame with a UTC `DatetimeIndex` named `time` holding the bar's **open** time, strictly increasing. Columns are float64: `bid_open bid_high bid_low bid_close ask_open ask_high ask_low ask_close volume`. `validate_bars` enforces this; every producer calls it, and every consumer may assume it. Research works in float64. `Decimal` stays at the broker boundary.

## Market data (`market_data`)

- **Source port** (`application/ports.py`): `MinuteBarSource.minute_bars(symbol, day: date) -> bar frame`. It returns that UTC day's M1 bars, which may be empty (weekends, holidays). `MinuteBarSource.name` is where the bars come from (`dukascopy`, `csv`, `csv with assumed spread`), recorded per stored day.
- **Store port:** `BarStore.write(symbol, timeframe, bars)`, `BarStore.read(symbol, timeframe, start=None, end=None)`, `BarStore.days(symbol) -> set[date]` (M1 days already stored). `timeframe` is a `StoredTimeframe` (`Timeframe | "M1"`): M1 is a storage timeframe only, so strategies cannot be configured on it. `read` returns open times in `[start, end)`; on the same open time a newer write wins.
  - **Data sources per day:** `BarStore.record_source(symbol, days, source)` adds a source to each UTC day (a day keeps every source written to it), and `BarStore.sources(symbol, start=None, end=None) -> set[str]` returns the sources of the stored days holding M1 bars with open time in `[start, end)`, the same range arguments as `read`. A stored day with no recorded source (stored before sources were kept) counts as `unknown` (`UNKNOWN_SOURCE`). A backtest report uses it to say "source: dukascopy" or "source: csv with assumed spread".
- **Ingest use case** (`application/ingest.py`): `ingest(source, store, symbol, start, end, *, merge_stored=False)` covers the days between `start` and `end` inclusive, stores M1, records `source.name` for each stored day, then rebuilds M15/H1/H4/D1 for the New York sessions touching the written days. Returns a report: days fetched, days empty, days failed (with reasons), days already stored.
  - By default (Dukascopy) it fetches only missing days, so it is idempotent and resumable. Empty days are not stored, so they are asked for again on the next run (the Dukascopy raw cache makes that free for settled days). `desk data fetch` ends at yesterday (UTC), because today's file is incomplete.
  - With `merge_stored=True` (CSV import) it writes every day the source holds and merges it into what is stored (on the same minute the new bar wins), because a file in another time zone holds only part of the UTC days at its edges: HistData's monthly files are in UTC-5, so the January file ends at 04:59 UTC on 1 February and the February file holds the rest of that day. Re-running an import rewrites the same rows, so it stays idempotent.
- **Resampling** (`domain/resample.py`): M15 and H1 align to UTC. **H4 and D1 align to the New York close** (17:00 America/New_York, DST-aware): D1 runs 17:00 NY → 17:00 NY, giving five bars a week, and H4 bars start at 17:00 NY plus multiples of 4h. Aggregation: open = first, high = max, low = min, close = last (for bid and ask separately), volume = sum. Periods with no M1 bars are dropped, never filled.
  - **Weekend minutes are dropped** before resampling to any derived timeframe: minutes whose FX trade date (rolling at 17:00 New York) is a Saturday or Sunday, i.e. stray ticks after the Friday 17:00 NY close or before the Sunday 17:00 NY open. A week never gets a stub weekend D1 bar or stray H4/H1/M15 bars. Stored M1 keeps them as delivered.
- **Dukascopy adapter** (`infrastructure/dukascopy.py`):
  - Files: `https://datafeed.dukascopy.com/datafeed/{SYMBOL}/{YYYY}/{MM-1:02d}/{DD:02d}/{BID|ASK}_candles_min_1.bi5`. The month is zero-based.
  - Format: LZMA-compressed, 24-byte big-endian records `(seconds_from_day_start: int32, open, close, low, high: int32 in points, volume: float32)`. Points are 1e-5 for 5-digit pairs and 1e-3 for JPY pairs.
  - The field order is from public documentation and not yet checked against a live file, so each decoded day is checked for the two ways a wrong order shows up, and fails with `DukascopyFormatError` naming the files and the suspected field order:
    - high/low inconsistent with open/close in at least half of the non-flat bars of a file (a low/high/open/close mix-up);
    - open and close swapped, which OHLC validation cannot see because it is symmetric in open and close. On real candles each minute opens near the previous minute's close, so over consecutive traded minutes r = median |open[t] − close[t−1]| / median |close[t] − open[t]| is small. With at least 30 consecutive pairs, r > 0.8 on either side fails the day. (Swapped random-walk data gives r ≈ 1 to 1.4; when every body is zero the order cannot matter and the check is skipped.)
  - A few inconsistent bars among good ones, or a crossed quote (ask below bid), are reported as **invalid bars** with their times, not as a field-order problem. Either way the day fails, is reported, and is retried on the next run.
  - Behaviour: join BID and ASK on time; httpx with timeout, retries with backoff, honors `Retry-After` on HTTP 429 up to a cap (`MAX_RETRY_AFTER_SECONDS`, failing fast above it), and applies a polite request delay; cache raw `.bi5` files under `data/raw/dukascopy/`. A missing file or a zero-length body means "no bars".
  - Flat filler minutes (zero volume in both files) are dropped; `volume` is the BID file's volume. Raw files, including "no file", are cached only for days at least two days old, since recent days may not be published yet, and **only after the day decodes and validates**, so a bad 200 body (an HTML page, a truncated file) is never cached. Decode errors name the URL, and the cache file when the body came from the cache.
- **CSV adapter:** reads M1 bid (and optionally ask) CSVs, such as HistData or broker exports. Without ask prices, ask = bid + a configured fixed spread (`desk data import-csv` defaults to one pip). HistData times are EST without DST (UTC-5) by default. The source name is `csv` when every file has ask prices and `csv with assumed spread` when any does not; then `desk data import-csv` prints a warning (stderr) that costs on those days are assumed, not real.
- **Parquet store** (`infrastructure/parquet_store.py`): `data/bars/{SYMBOL}/{TF}/{YYYY}.parquet`, plus a per-symbol source manifest `data/bars/{SYMBOL}/sources.json` (`{"YYYY-MM-DD": ["source", ...]}`, written atomically). `desk data status` lists the stored sources.
- **FX calendar** (`domain/calendar.py`): a trade date runs from 17:00 New York (DST-aware) on the previous day to 17:00 New York, the same sessions as the D1 bars. `trade_dates(times)` gives the trade date of instants such as bar opens (17:00 NY starts the next date); `closing_trade_dates(times)` of close stamps (a close at 17:00 NY ends its date). `missing_trade_days(index, start, end)` lists the Monday-to-Friday trade dates whose whole session lies in `[start, end)` and that have no bar, except 25 December and 1 January (market holidays, never reported); sessions cut by the window's edges are not checked. `day_of_week`, the Sharpe ratio and the backtest's data warning all use it.
- **Tests** use recorded or synthesised fixtures, never the network.

## Building blocks (`strategies/domain/blocks/`)

Interfaces are in `blocks/base.py` (done). Each block is a params model plus a class, registered in `blocks/registry.py` as `BLOCKS: dict[str, BlockDefinition]`. The 26 blocks, their names, parameters and defaults are exactly the catalogue in `strategies/PROMPT.md`, and a test parses PROMPT.md's tables and compares them to the registry.

- **Indicators** (`strategies/domain/indicators.py`): SMA, EMA, Wilder ATR, Wilder RSI, ADX, Bollinger bands, Donchian highest/lowest, swing high/low. All computed on bid prices, with NaN during warm-up. Each one is tested against TA-Lib.
- **No lookahead, proven per block:** for random cut points t, a block computed on `bars[:t+1]` gives the same value at t as one computed on the full frame. One generic property test covers every registered block; `channel_opposite` is also run on the levels of each range provider (`channel_breakout` and `range_breakout`).
- **Signals during warm-up** (indicator NaN) are False. Filters during warm-up don't permit.
- **Times** are UTC `HH:MM`. A bar's time of day is its open time. In YAML they must be quoted (`"16:00"`): unquoted, YAML reads `16:00` as the number 960, and a time param given a number fails validation with the hint "quote times, e.g. '16:00'". PROMPT.md says so.
- **Lookback.** `BlockDefinition.lookback(params, timeframe) -> int` is the bars of history a block needs for its output at bar i to equal the full-history value (to 1e-9). Recursive indicators count enough bars for the seed to wash out: 9 per period for Wilder smoothing (ATR, RSI, ADX twice), 5 per period for an EMA. `range_breakout` needs a day of bars. Every registered block sets it, and a test checks that. `StrategySession.warmup_bars` is the longest lookback of a strategy's blocks times 3.
- **Time-of-day blocks are intraday only.** `BlockDefinition.intraday_only` is set for `range_breakout`, `session_window` and `session_end`; the validator reports them on H4 or D1 as an error.
  - `session_window` permits bars whose open time is in `[start, end)`.
  - `range_breakout` builds each day's range from bars opening in `[range_start, range_end)` and signals on every bar opening in `[range_end, entry_until)` whose close breaks the range (plus the buffer). It exposes `range_high/range_low` and sets `Entries.max_one_per_day`: the strategy acts on at most one PERMITTED signal per side per UTC day (see "Permitted signals" below), so a first break blocked by a filter doesn't use up the day.
  - `session_end` closes a trade when the next bar would open at or after `time`. The next open is the bar's open plus the timeframe (never bar i+1's actual time), so a bar followed by midnight compares 00:00.
  - `range_breakout` windows lie inside one UTC day (`range_start < range_end < entry_until`); windows crossing midnight are rejected in M1.
  - `day_of_week` uses the bar's FX trade date, which rolls at 17:00 New York (DST-aware), so the NY-close D1 and H4 bars that open on Sunday evening UTC count as Monday.
- **Channels:** Donchian levels (`channel_breakout`, `channel_trailing`) cover the previous N bars and exclude the current one; swing levels (`swing_point`) cover the last N bars including the signal bar.
- **Stops during warm-up are NaN.** The engine treats a non-finite initial stop as "no trade", like a stop on the wrong side.
- **Exits** propose: `fixed_rr_target` and `band_mid_target` set `target` (`band_mid_target` sets `close` instead when the close has already reached the band); `atr_trailing` and `breakeven_after_r` propose `stop`; `channel_trailing`, `opposite_signal`, `time_stop` and `session_end` set `close`. `time_stop` counts the entry bar as bar one.
- **`trend_filter`** supports `timeframe: same` only in M1; other values fail validation (known gap).
- **Requirements** (`BlockDefinition.requires`; what an entry makes available is `BlockDefinition.provides`: every entry provides `entry_signals`, and `channel_breakout` and `range_breakout` also provide `range_levels`):
  - `channel_opposite` requires range levels, so it pairs with `channel_breakout` or `range_breakout` only.
  - `opposite_signal` requires entry signals.
  - `carry_filter` requires `rate_differential`. No rate data exists until M4, so the validator reports it as "needs data not available yet" and the carry baseline is skipped in M1.

## Permitted signals (`strategies/domain/entry_signals.py`)

`permitted_entries(strategy, ctx, entries)` turns an entry's raw signals into the ones a strategy acts on, in this order: every filter must permit the side; the spec's direction removes the other side; if `entries.max_one_per_day`, only the first remaining signal per side per UTC day is kept (`first_per_utc_day`). It is pure and causal. `entry_permissions` is the same without the once-per-day step, which needs memory across bars: `StrategySession` (M2) applies it bar by bar with an explicit `SessionState` (see "Per-bar decisions"), and `permitted_entries` remains the vectorised equivalent used to test that.

## Per-bar decisions (`strategies/domain/session.py`)

`StrategySession(strategy, instrument, timeframe)` is the one place that turns closed bars into trade decisions (docs/M2-DESIGN.md, "Parity"). The engine and the live desk both use it. `on_bar_close(bars, position, state, rate_differential=None) -> BarDecision` decides at the last bar of a window of at least `warmup_bars` bars; `prepare(bars)` computes the blocks' arrays once for a whole frame and `PreparedBars.decide(i, position, state)` decides at bar i with the same code, which is how the engine avoids recomputing indicators per bar. A `BarDecision` carries `close_reason`, a tightened `stop`, the nearest `target`, `best_price`, an `entry` intent (`side`, `signal_time`, `stop_for(fill)`, `take_profit`) or `skips` (`in_position`, `both_directions`), and the next `SessionState` (the UTC day of the last permitted signal per side, which is how `first_per_utc_day` works one bar at a time).

## Strategy spec and validator (`strategies`)

- `StrategySpec` (domain) is the YAML config in PROMPT.md's format. Validation covers:
  - known block names of the right kind, and params that pass each block's params model;
  - 1 to 4 `tunable` paths, each resolving to a numeric param, with `low < high` and the configured value inside `[low, high]`;
  - pairs known to `INSTRUMENTS`;
  - block requirements met;
  - time-of-day blocks only on M15 or H1 (`intraday_only`);
  - `missing_blocks` listed back.
- The YAML loader (infrastructure) rejects duplicate keys.
- `validate_inbox` (application) checks every `*.yaml` in a folder and returns one report per file: ok or errors, missing blocks, unmet data needs, and the baseline to beat (same pair and timeframe).

## Backtest engine (`research`)

Pure domain code: `run_backtest(strategy, bars, instrument, config) -> BacktestResult`, where `strategy` is the spec with its blocks built (`build_strategy(spec, registry)`). One position per strategy at a time.

- **Entry:** a permitted signal (see "Permitted signals") at the close of bar i enters at the open of bar i+1 if the position will be flat then: flat at the close of bar i, or closing at the open of bar i+1 because an exit said `close` at bar i's close. The exit fills first, then the entry, so an `opposite_signal` reversal enters at the same open. A signal while the position stays open is recorded as skipped with reason `in_position`. The engine takes every close decision (exits, stops, targets, entries, skips) from `StrategySession`; it keeps fills, intrabar handling, costs and metrics, and calls the risk domain's sizing. With a risk policy it also simulates the policy's loss limits (see "Loss limits in backtests").
  - Long fills at `ask_open[i+1] + slippage`; short at `bid_open[i+1] - slippage`.
  - The initial stop comes from the stop rule (`signal_index=i`, the fill price). It must lie beyond the exit side's own price at that open: a long needs `stop < bid_open[i+1]`, a short `stop > ask_open[i+1]`. Otherwise (a stop inside the spread, which a broker would refuse) or when the stop isn't finite, the trade is skipped as `invalid_stop`. So the entry bar can never gap through its own stop.
  - A stop closer to the fill than `min_stop_pips` (default 1.0) is skipped as `stop_too_close`.
  - If both long and short fire at once, there is no trade (`both_directions`).
- **Size:** a full stop-out without a gap costs at most `risk_pct` of equity, costs included, and the notional is capped by leverage. There is one formula: the engine calls `risk.domain.sizing.size_position` (Decimal, the risk manager's), converting floats at its boundary (prices and equity rounded to 1e-10, so float noise does not leak in). Research keeps no copy; `research/domain/sizing.py` only converts P&L to the account currency.
  - Loss per unit at the stop, rounded up: `(|entry - stop| + slippage) * rate(stop exit price) + 2 * commission per unit`.
  - Formula: `units = floor(min(equity * risk_pct / loss_per_unit, max_leverage * equity / (entry * rate(entry))) / unit_step) * unit_step`, every division rounded toward the smaller position, so `units * loss_per_unit <= budget` holds exactly.
  - Below `min_units`, the trade is skipped (`size_below_minimum`).
  - Defaults: `risk_pct` 0.5, `max_leverage` 30 (the FCA/CySEC/ASIC retail cap on majors), `min_stop_pips` 1.0, account USD, start equity 10,000. `BacktestConfig` rejects `risk_pct` above 100. The engine's own `min_stop_pips` check (above) runs before sizing, in floats with a 1e-9 slack, so it is not repeated inside `size_position`.
  - Conversion: if the quote currency is USD the rate is 1; if the base is USD, divide by the price. Anything else is an error in M1 (`risk.domain.sizing.UnsupportedConversion`).
  - R multiples stay relative to the price risk `|entry - stop|`, so a full stop-out is slightly worse than -1R after costs.
- **Each bar while open** (the entry bar included, after the open). Longs are checked on bid prices; shorts are the mirror on ask.
  1. **Gap:** if `bid_open <= stop`, exit at `bid_open - slippage`.
  2. **Stop:** if `bid_low <= stop`, exit at `stop - slippage`.
  3. **Target:** if `bid_high >= target`, exit at `target`.

  A stop and a target in the same bar means the **stop is assumed first**, conservatively. The gap check also runs on the entry bar, but can't fire there because the stop lies beyond the exit side's open. A bar that opens beyond the target fills at the target, or at the bar's worst traded price (`bid_low` for a long, `ask_high` for a short) when the whole bar lies beyond it, so every fill is a price the bar traded; never the better open.
- **At the close of each bar while open:**
  - Update `best_price`, then call every exit's `on_close` in spec order.
  - Any `close` means exit at the next open at market.
  - Stops: the engine applies the tightest of the current stop and all proposals, and never widens.
  - Targets: of the targets proposed at this close, the one nearest the price wins; with no proposal the current target stays.
- **Costs:**
  - Spread comes from the bid/ask data.
  - `commission_per_lot` is 3.5 USD per side per 100k units by default.
  - `slippage_pips` is 0.2 by default.
  - Swap is not modelled (it lands in M6; it flatters carry).
- **End of data:** an open trade closes at the last `bid_close` less slippage (long) or `ask_close` plus slippage (short), with reason `end_of_data`. Like every market exit it pays slippage; before M2 it did not, which flattered results by one slippage on the final open trade.
- **Output:**
  - Trades: signal time, entry and exit time and price, side, units, initial stop, exit reason, P&L in USD and R, commission.
  - The equity curve, marked to market at each close.
  - Metrics: net P&L, return %, CAGR, max drawdown %, Sharpe (daily returns, √252), profit factor, win rate, trade count, average R, exposure %.
  - Days are FX trade dates (17:00 New York roll, `closing_trade_dates`), for the Sharpe ratio and the report's `equity_daily`, so an intraday curve and the same P&L sampled at the New York close give the same Sharpe.
  - Invariants, tested on the runnable baselines over gappy bars: every entry lies in the entry bar's ask range (long, plus slippage) or bid range (short, minus slippage); every exit in the exit bar's bid range (long, `[bid_low - slippage, bid_high]`) or ask range (short, `[ask_low, ask_high + slippage]`); and no lookahead, both in the permitted signals up to bar t and in everything the engine has done by bar t.
- **Settings come from the risk policy:** the CLI loads `config/risk.yaml` with the risk policy loader and builds `BacktestConfig` with `risk_pct = per_trade.risk_pct` (`backtest_config(policy)`); without a valid policy it refuses to backtest. Every entry point (`backtest_bars`, `backtest_spec`, `compare_with_baselines`) takes a required `policy` and refuses a `risk_pct` above `per_trade.max_risk_pct` (`RiskAbovePolicy`), so the ceiling cannot be skipped by calling a use case directly; `run_backtest`, the domain function, does not check it.
- **Missing data:** the use case lists the weekday trade dates without bars in the range asked for (or the bars' own span) with `missing_trade_days`. 25 December and 1 January are never listed. The CLI prints them as a warning, and the report shows them (markdown "Data warning", JSON `missing_trade_days`) with the data source when known (the CLI names the Parquet store).
- **CLI** (`entrypoints`):
  - `desk data fetch --symbol EURUSD --start 2015-01-01 --end 2025-12-31`
  - `desk data import-csv …`
  - `desk strategy validate [paths…]`
  - `desk backtest <spec.yaml> [--start --end] [--pair]` (prints the metrics and the comparison with the best baseline on the same pair and timeframe, and writes `reports/backtests/<name>-<PAIR>-<UTC timestamp>.md` and `.json`; the pair keeps multi-pair runs apart)
  - `desk backtest --baselines`

Walk-forward, Optuna tuning and stress tests are M6.

## Loss limits in backtests (M2)

`run_backtest(..., policy=...)` simulates the risk policy's daily and weekly loss limits and its drawdown kill switch with a `RiskBook`, the way the live loop does (`research/domain/loss_limits.py`). Without a `policy` there are no limits. `backtest_bars`, `backtest_spec` and `compare_with_baselines` always pass theirs, so baselines run under the same limits as the candidate.

- **When:** at every bar close, after the intrabar exits, the book takes the marked equity (as the loop refreshes the book at each strategy-bar close). The book starts at the first bar's open with the start equity. The day rolls at 17:00 New York and the week at the Sunday 17:00 New York open, as in `RiskBook`; the baseline is the equity at the first close after the roll.
- **Blocked entries:** an entry decided at a close is dropped, and recorded as skipped (the signal's own time and side), while a limit is hit. Reasons, in the risk manager's order: `kill_switch` (the drawdown limit was hit at this close or an earlier one), `daily_limit` (until the next trade date), then `weekly_limit` (until the next week). A reversal entry is blocked the same way; the closing exit still happens.
- **Drawdown:** the kill switch engages at the first close where equity is at or below the peak less `max_drawdown_pct`, and blocks every entry for the rest of the run. Live it engages when an entry is evaluated, so the two differ only if equity recovers above the limit before the next signal.
- **Open positions keep their stops** and their exit rules: a limit never closes a trade, as live.
- **Result:** `BacktestResult.breaches` lists each breach (`limit` daily, weekly or drawdown; close `time`; marked `equity`), once per trade date, week or run. The report has a "Loss-limit breaches" section (markdown) and `limit_breaches` and `limit_warning` (JSON); `desk backtest` prints one `warning: loss limits hit: ...` line when any limit was hit. Skipped counts include the new reasons.
- **Not modelled:** the per-currency cap, `max_open_trades` and news (one strategy, one pair, no event data in research).
