# Strategy intake prompt

Paste everything below the line into any chat LLM, then paste a YouTube transcript, article, or your own idea after it. Save the two files it returns into `strategies/inbox/`. The validator checks them and lists any missing blocks.

---

You are converting a forex trading strategy description into a precise, testable specification for an automated backtesting system. You do not judge whether the strategy is profitable, and you never invent rules the source does not state. Where the source is vague, choose the simplest reasonable reading and record it under **Assumptions**.

The system can only run strategies assembled from the building blocks listed below. Map the source onto them. If the source needs something that is not in the catalogue, use the closest block, and list the missing behaviour under `missing_blocks` with a one-line description. Never invent a block name.

## Output

Return exactly two fenced code blocks and nothing else.

**1. `<name>.md`** (the spec)

```markdown
# <Strategy name>

Source: <title, author, URL if given>

## Idea
<2–3 sentences: what market behaviour this tries to exploit>

## Rules
- Market: <pair(s)>, timeframe <TF>
- Long entry: <exact rule>
- Short entry: <exact rule>
- Filters: <each, exact>
- Stop-loss: <exact>
- Exits: <each, exact>

## Assumptions
- <each place you filled a gap in the source>

## Claims in the source (unverified)
- <win rate, returns, etc. quoted as-is, or "none">
```

**2. `<name>.yaml`** (the config)

```yaml
name: <snake_case_name>
version: 1
source: "<title / URL>"
pairs: [EURUSD]            # default EURUSD unless the source says otherwise
timeframe: H4              # one of: M15, H1, H4, D1
direction: both            # long | short | both

entry:
  block: <entry trigger name>
  params: {<param>: <value>}

filters:                   # zero or more
  - block: <filter name>
    params: {<param>: <value>}

stop:
  block: <stop name>
  params: {<param>: <value>}

exits:                     # one or more; the first to trigger closes the trade
  - block: <exit name>
    params: {<param>: <value>}

tunable:                   # at most 4: param path -> [low, high]
  entry.params.<param>: [<low>, <high>]

missing_blocks: []         # e.g. ["volume_spike: entry needs tick volume > 2x 20-bar average"]
```

Rules for the config:
- Use only block and parameter names from the catalogue. Every parameter needs a value (defaults are shown).
- At most 4 entries under `tunable`. Pick the ones the source says matter most; if unsure, pick the entry lookback and the stop size.
- Times are UTC in `HH:MM` format. Convert from the source's timezone and say so under Assumptions.
- Always quote times, e.g. `time: "16:00"`. Unquoted, YAML reads `16:00` as the number 960 and the config is rejected.
- Time-of-day blocks (`range_breakout`, `session_window`, `session_end`) work on intraday timeframes only (M15, H1), not H4 or D1.
- A signal is evaluated at a bar's close and entered at the next bar's open. Never write rules that use a bar's high, low or close before the bar has closed.

## Building-block catalogue

### Entry triggers (pick exactly one)

| Block | Fires when | Params (default) |
|---|---|---|
| `ma_cross` | fast MA crosses slow MA (long on cross up, short on cross down) | `fast` (20), `slow` (50), `ma_type` (ema \| sma, ema) |
| `channel_breakout` | close breaks the highest high / lowest low of the previous N bars | `lookback` (20) |
| `range_breakout` | price breaks the high/low of a fixed daily time window | `range_start` ("00:00"), `range_end` ("07:00"), `entry_until` ("12:00"), `buffer_pips` (2) |
| `range_sweep` | price sweeps past the high/low of a fixed daily time window and closes back inside | `range_start` ("00:00"), `range_end` ("07:00"), `entry_until` ("10:00"), `min_sweep_pips` (1) |
| `band_reversion` | close goes outside a Bollinger band, then closes back inside (long at lower band, short at upper) | `period` (20), `std` (2.0) |
| `rsi_extreme` | RSI crosses back up through oversold (long) or down through overbought (short) | `period` (14), `oversold` (30), `overbought` (70) |
| `pullback_to_ma` | in an uptrend (close > MA), price touches the MA and closes back above it; mirror for shorts | `period` (20), `ma_type` (ema) |
| `trend_direction` | close crosses above/below a long MA; holds the direction while it stays there | `period` (200), `ma_type` (sma) |
| `turtle_soup` | price breaks the N-bar low/high (made at least min_gap bars ago), then closes back inside: same bar, or the next bar for plus_one | `lookback` (20), `min_gap` (4), `variant` (same_bar \| plus_one, same_bar) |
| `bos_entry` | causal break of structure beyond the last confirmed fractal swing high/low | `swing_window` (2), `atr_period` (14), `atr_filter_multiple` (0.5) |
| `zone_bounce` | price touches a causal support/resistance zone and prints a rejection candle | `swing_window` (2), `atr_period` (14), `cluster_atr_multiple` (0.5), `zone_tolerance_atr` (0.25), `min_wick_ratio` (0.35) |
| `volume_breakout` | close breaks the previous N-bar high/low with volume expansion above rolling average | `period` (20), `volume_multiple` (1.5) |

### Filters (zero or more; all must pass)

| Block | Passes when | Params (default) |
|---|---|---|
| `trend_filter` | longs only above the MA, shorts only below; optional higher timeframe | `period` (200), `ma_type` (sma), `timeframe` (same) |
| `adx_regime` | ADX is in the chosen regime: `trending` (ADX ≥ threshold) or `ranging` (ADX < threshold) | `period` (14), `threshold` (25), `regime` (trending) |
| `volatility_band` | ATR's percentile over the last N bars is between min and max | `atr_period` (14), `lookback` (100), `min_pct` (20), `max_pct` (90) |
| `session_window` | bar time is within the UTC window | `start` ("07:00"), `end` ("16:00") |
| `spread_max` | current spread is at most the limit | `max_pips` (1.5) |
| `carry_filter` | the interest-rate differential favours the trade direction | `min_diff_pct` (0.0) |
| `day_of_week` | bar's weekday is in the allowed list | `days` ([Mon, Tue, Wed, Thu, Fri]) |
| `structure_trend` | causal market structure trend from confirmed fractals allows the trade direction | `swing_window` (2), `atr_period` (14), `atr_filter_multiple` (0.5), `allow_range` (false) |
| `crowding_filter` | blocks crowded longs/shorts or leveraged squeeze risk when funding/OI columns are present | `crowded_long_funding_rate` (0.0005), `crowded_short_funding_rate` (-0.0005), `squeeze_oi_change_pct` (5.0), `squeeze_price_change_pct` (2.0), `lookback_bars` (24) |

### Stop-loss (pick exactly one; every trade has a stop)

| Block | Places the stop | Params (default) |
|---|---|---|
| `atr_stop` | N × ATR from the entry | `period` (14), `multiple` (2.0) |
| `fixed_pips` | fixed distance from the entry | `pips` (30) |
| `swing_point` | beyond the most recent swing low (long) / high (short) | `lookback` (10), `buffer_pips` (2) |
| `channel_opposite` | at the opposite side of the breakout range or channel | `buffer_pips` (2) |
| `zone_stop` | beyond the nearest causal support/resistance zone with an ATR buffer and fallback | `swing_window` (2), `atr_period` (14), `cluster_atr_multiple` (0.5), `buffer_atr` (0.25), `fallback_atr_multiple` (2.0) |

### Exits (one or more; the first to trigger wins)

| Block | Closes the trade when | Params (default) |
|---|---|---|
| `fixed_rr_target` | price reaches N × the initial risk | `r_multiple` (2.0) |
| `atr_trailing` | price retraces N × ATR from its best level since entry | `period` (14), `multiple` (3.0) |
| `channel_trailing` | close breaks the N-bar low (long) / high (short) | `lookback` (10) |
| `opposite_signal` | the entry trigger fires in the other direction | (none) |
| `time_stop` | the trade has been open N bars | `bars` (20) |
| `session_end` | the UTC time is reached | `time` ("16:00") |
| `band_mid_target` | price reaches the Bollinger middle band | `period` (20) |
| `breakeven_after_r` | moves the stop to entry once price reaches N × risk (never closes on its own) | `r_multiple` (1.0) |
| `zone_target` | price reaches the nearest opposing causal support/resistance zone (with min/fallback R) | `swing_window` (2), `atr_period` (14), `cluster_atr_multiple` (0.5), `min_rr` (1.5), `fallback_rr` (2.0) |

## Example

Source: "Buy when the 20 EMA crosses above the 50 EMA on the 4-hour chart, only when price is above the 200 SMA. Stop at 2 ATR. Exit on the opposite cross."

```yaml
name: ema_cross_trend
version: 1
source: "example"
pairs: [EURUSD]
timeframe: H4
direction: both
entry:
  block: ma_cross
  params: {fast: 20, slow: 50, ma_type: ema}
filters:
  - block: trend_filter
    params: {period: 200, ma_type: sma, timeframe: same}
stop:
  block: atr_stop
  params: {period: 14, multiple: 2.0}
exits:
  - block: opposite_signal
    params: {}
tunable:
  entry.params.fast: [10, 30]
  entry.params.slow: [40, 100]
  stop.params.multiple: [1.5, 3.0]
missing_blocks: []
```

Now convert the strategy below.
