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
  - Behaviour: join BID and ASK on time; httpx with timeout, retries with backoff and a polite rate limit; cache raw `.bi5` files under `data/raw/dukascopy/`. A missing file or a zero-length body means "no bars".
  - Flat filler minutes (zero volume in both files) are dropped; `volume` is the BID file's volume. Raw files, including "no file", are cached only for days at least two days old, since recent days may not be published yet, and **only after the day decodes and validates**, so a bad 200 body (an HTML page, a truncated file) is never cached. Decode errors name the URL, and the cache file when the body came from the cache.
- **CSV adapter:** reads M1 bid (and optionally ask) CSVs, such as HistData or broker exports. Without ask prices, ask = bid + a configured fixed spread (`desk data import-csv` defaults to one pip). HistData times are EST without DST (UTC-5) by default. The source name is `csv` when every file has ask prices and `csv with assumed spread` when any does not; then `desk data import-csv` prints a warning (stderr) that costs on those days are assumed, not real.
- **Parquet store** (`infrastructure/parquet_store.py`): `data/bars/{SYMBOL}/{TF}/{YYYY}.parquet`, plus a per-symbol source manifest `data/bars/{SYMBOL}/sources.json` (`{"YYYY-MM-DD": ["source", ...]}`, written atomically). `desk data status` lists the stored sources.
- **Tests** use recorded or synthesised fixtures, never the network.

## Building blocks (`strategies/domain/blocks/`)

Interfaces are in `blocks/base.py` (done). Each block is a params model plus a class, registered in `blocks/registry.py` as `BLOCKS: dict[str, BlockDefinition]`. The 26 blocks, their names, parameters and defaults are exactly the catalogue in `strategies/PROMPT.md`, and a test parses PROMPT.md's tables and compares them to the registry.

- **Indicators** (`strategies/domain/indicators.py`): SMA, EMA, Wilder ATR, Wilder RSI, ADX, Bollinger bands, Donchian highest/lowest, swing high/low. All computed on bid prices, with NaN during warm-up. Each one is tested against TA-Lib.
- **No lookahead, proven per block:** for random cut points t, a block computed on `bars[:t+1]` gives the same value at t as one computed on the full frame. One generic property test covers every registered block.
- **Signals during warm-up** (indicator NaN) are False. Filters during warm-up don't permit.
- **Times** are UTC `HH:MM`. A bar's time of day is its open time.
  - `session_window` permits bars whose open time is in `[start, end)`.
  - `range_breakout` builds each day's range from bars opening in `[range_start, range_end)` and signals on bars opening in `[range_end, entry_until)` whose close breaks the range (plus the buffer). It fires at most once per side per day, and exposes `range_high/range_low`.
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

## Strategy spec and validator (`strategies`)

- `StrategySpec` (domain) is the YAML config in PROMPT.md's format. Validation covers:
  - known block names of the right kind, and params that pass each block's params model;
  - 1 to 4 `tunable` paths, each resolving to a numeric param, with `low < high` and the configured value inside `[low, high]`;
  - pairs known to `INSTRUMENTS`;
  - block requirements met;
  - `missing_blocks` listed back.
- The YAML loader (infrastructure) rejects duplicate keys.
- `validate_inbox` (application) checks every `*.yaml` in a folder and returns one report per file: ok or errors, missing blocks, unmet data needs, and the baseline to beat (same pair and timeframe).

## Backtest engine (`research`)

Pure domain code: `run_backtest(strategy, bars, instrument, config) -> BacktestResult`, where `strategy` is the spec with its blocks built (`build_strategy(spec, registry)`). One position per strategy at a time.

- **Entry:** when flat and `entries.long[i] & permits.long[i]` (or short) at the close of bar i, enter at the open of bar i+1.
  - Long fills at `ask_open[i+1] + slippage`; short at `bid_open[i+1] - slippage`.
  - The initial stop comes from the stop rule (`signal_index=i`, the fill price). A stop on the wrong side of the fill means the trade is skipped and recorded as skipped.
  - If both long and short fire at once, there is no trade.
- **Size:**
  - Formula: `units = floor(equity * risk_pct / (|entry - stop| * quote_to_account_rate) / unit_step) * unit_step`.
  - Below `min_units`, the trade is skipped.
  - Defaults: `risk_pct` 0.5, account USD, start equity 10,000.
  - Conversion: if the quote currency is USD the rate is 1; if the base is USD, divide by the price. Anything else is an error in M1.
- **Each bar while open** (the entry bar included, after the open). Longs are checked on bid prices; shorts are the mirror on ask.
  1. **Gap:** if `bid_open <= stop`, exit at `bid_open - slippage`.
  2. **Stop:** if `bid_low <= stop`, exit at `stop - slippage`.
  3. **Target:** if `bid_high >= target`, exit at `target`.

  A stop and a target in the same bar means the **stop is assumed first**, conservatively. A gap check doesn't apply on the entry bar.
- **At the close of each bar while open:**
  - Update `best_price`, then call every exit's `on_close` in spec order.
  - Any `close` means exit at the next open at market.
  - Stops: the engine applies the tightest of the current stop and all proposals, and never widens.
  - Targets: of the targets proposed at this close, the one nearest the price wins; with no proposal the current target stays. A bar that opens beyond the target fills at the target (conservative).
- **Costs:**
  - Spread comes from the bid/ask data.
  - `commission_per_lot` is 3.5 USD per side per 100k units by default.
  - `slippage_pips` is 0.2 by default.
  - Swap is not modelled (it lands in M6; it flatters carry).
- **End of data:** an open trade closes at the last `bid_close` (long) or `ask_close` (short), with reason `end_of_data`.
- **Output:**
  - Trades: signal time, entry and exit time and price, side, units, initial stop, exit reason, P&L in USD and R, commission.
  - The equity curve, marked to market at each close.
  - Metrics: net P&L, return %, CAGR, max drawdown %, Sharpe (daily returns, √252), profit factor, win rate, trade count, average R, exposure %.
- **CLI** (`entrypoints`):
  - `desk data fetch --symbol EURUSD --start 2015-01-01 --end 2025-12-31`
  - `desk data import-csv …`
  - `desk strategy validate [paths…]`
  - `desk backtest <spec.yaml> [--start --end] [--pair]` (prints the metrics and the comparison with the best baseline on the same pair and timeframe, and writes `reports/backtests/<name>-<PAIR>-<UTC timestamp>.md` and `.json`; the pair keeps multi-pair runs apart)
  - `desk backtest --baselines`

Walk-forward, Optuna tuning and stress tests are M6.
