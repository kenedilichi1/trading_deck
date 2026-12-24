# Asian Range Sweep

Source: Classic Asian-session liquidity sweep / failed London-open breakout reversal.

## Idea
During the quiet Asian session (00:00–07:00 UTC), price forms a consolidation range. Early in the London session (07:00–10:00 UTC), price often sweeps briefly beyond the Asian high or low to trigger stops and breakout orders. If the bar fails to hold outside and closes back inside the range, the strategy fades the failed breakout.

## Rules
- Market: EURUSD, timeframe M15
- Long entry: bar opens in [07:00, 10:00) UTC, bid low breaks below Asian low by at least `min_sweep_pips` (1.0), and bid close finishes back inside (> Asian low).
- Short entry: bar opens in [07:00, 10:00) UTC, bid high breaks above Asian high by at least `min_sweep_pips` (1.0), and bid close finishes back inside (< Asian high).
- Filters: spread ≤ 1.5 pips; Monday–Friday only.
- Stop-loss: `swing_point` with `lookback: 1` and `buffer_pips: 2.0` (just beyond the sweep wick extreme).
- Exits: fixed 2.0R target or session end at 16:00 UTC.

## Assumptions
- All times are UTC.
- Asian range is defined strictly from bars opening in [00:00, 07:00) UTC.
- At most one permitted signal per side per day.

## Claims in the source (unverified)
- None — must be validated against `london_breakout` on real EUR/USD M15 history after realistic costs.
