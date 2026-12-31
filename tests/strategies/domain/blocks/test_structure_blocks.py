"""Tests for the 7 causal MarketMap/crypto building blocks and zero-lookahead invariants."""

from collections.abc import Sequence
from typing import cast

import numpy as np
import pandas as pd
import pytest

from desk.shared.domain.primitives import Side
from desk.strategies.domain.blocks.base import EntryTrigger, ExitRule, Filter, StopRule, TradeState
from desk.strategies.domain.blocks.registry import BLOCKS
from tests.bar_fixtures import bars_from_closes, bars_from_ohlc, random_walk_bars
from tests.strategies.domain.blocks.block_fixtures import context, trade, where


def _uptrend_series_bars() -> pd.DataFrame:
    """Construct a clear HH/HL uptrend with confirmed fractals followed by a bullish BOS."""
    # Swing low ~100 -> high ~110 -> HL ~105 -> HH ~116 -> HL ~110 -> BOS > 116
    closes = [
        102.0,
        101.0,
        100.0,
        101.5,
        103.0,  # fractal low at idx 2 (100.0), confirmed at 4
        105.0,
        108.0,
        110.0,
        108.5,
        106.5,  # fractal high at idx 7 (110.0), confirmed at 9
        105.0,
        106.0,
        108.0,
        111.0,
        114.0,  # fractal low at idx 10 (105.0, HL), confirmed at 12
        116.0,
        114.0,
        112.0,
        110.0,
        111.5,  # HH at 15 (conf 17); HL at 18 (110.0)
        113.0,
        115.0,
        118.0,
        119.0,
        120.0,  # low at 18 confirmed at 20; BOS above 116 at idx 22
    ]
    return bars_from_closes(closes, wick=0.2, spread=0.01)


def _downtrend_series_bars() -> pd.DataFrame:
    """Mirror of uptrend: LH/LL downtrend followed by bearish BOS."""
    closes = [
        120.0,
        121.0,
        122.0,
        120.5,
        119.0,  # fractal high at 2 (122)
        117.0,
        114.0,
        112.0,
        113.5,
        115.5,  # fractal low at 7 (112)
        117.0,
        116.0,
        114.0,
        111.0,
        108.0,  # fractal high at 10 (117, LH)
        106.0,
        108.0,
        110.0,
        112.0,
        110.5,  # fractal low at 15 (106, LL); high at 18 (112, LH)
        109.0,
        107.0,
        104.0,
        103.0,
        102.0,  # BOS below 106 at idx 22
    ]
    return bars_from_closes(closes, wick=0.2, spread=0.01)


def _bars_with_varying_volume(n: int = 300, seed: int = 11) -> pd.DataFrame:
    bars = random_walk_bars(n, seed=seed, start_price=100.0, volatility=1.2, spread=0.05)
    rng = np.random.default_rng(seed + 100)
    out = bars.copy()
    out["volume"] = rng.lognormal(mean=4.5, sigma=0.7, size=n)
    return out


def _perturb_after(bars: pd.DataFrame, k: int) -> pd.DataFrame:
    """Wildly perturb all OHLCV (and optional funding/OI) strictly after index k."""
    out = bars.copy()
    if k + 1 < len(out):
        idx = out.index[k + 1 :]
        for col in (
            "bid_open",
            "bid_high",
            "bid_low",
            "bid_close",
            "ask_open",
            "ask_high",
            "ask_low",
            "ask_close",
        ):
            out.loc[idx, col] = out.loc[idx, col] * 1.5 + 50.0
        out.loc[idx, "volume"] = out.loc[idx, "volume"] * 10.0 + 9999.0
        if "funding_rate" in out.columns:
            out.loc[idx, "funding_rate"] = 0.05
        if "open_interest" in out.columns:
            out.loc[idx, "open_interest"] = out.loc[idx, "open_interest"] * 5.0
    return out


# --- 1. structure_trend --------------------------------------------------------------


def test_structure_trend_allows_long_in_uptrend_and_short_in_downtrend() -> None:
    defn = BLOCKS["structure_trend"]
    params = defn.params.model_validate(
        {"swing_window": 2, "atr_period": 3, "atr_filter_multiple": 0.2, "allow_range": False}
    )
    block = cast(Filter, defn.build(params))

    up_perm = block.permits(context(_uptrend_series_bars()))
    assert up_perm.long[-1]
    assert not up_perm.short[-1]

    down_perm = block.permits(context(_downtrend_series_bars()))
    assert down_perm.short[-1]
    assert not down_perm.long[-1]


def test_structure_trend_allow_range_permits_non_opposing_trend() -> None:
    defn = BLOCKS["structure_trend"]
    strict = cast(
        Filter,
        defn.build(
            defn.params.model_validate(
                {
                    "swing_window": 2,
                    "atr_period": 3,
                    "atr_filter_multiple": 0.2,
                    "allow_range": False,
                }
            )
        ),
    )
    permissive = cast(
        Filter,
        defn.build(
            defn.params.model_validate(
                {
                    "swing_window": 2,
                    "atr_period": 3,
                    "atr_filter_multiple": 0.2,
                    "allow_range": True,
                }
            )
        ),
    )
    bars = _uptrend_series_bars()
    p_strict = strict.permits(context(bars))
    p_perm = permissive.permits(context(bars))
    # On early RANGE bars, strict blocks both sides while allow_range allows both.
    assert not p_strict.long[0] and not p_strict.short[0]
    assert p_perm.long[0] and p_perm.short[0]
    # Once UP trend is established, allow_range still blocks shorts.
    assert p_perm.long[-1]
    assert not p_perm.short[-1]


# --- 2. bos_entry --------------------------------------------------------------------


def test_bos_entry_fires_long_on_bullish_bos_and_short_on_bearish_bos() -> None:
    defn = BLOCKS["bos_entry"]
    params = defn.params.model_validate(
        {"swing_window": 2, "atr_period": 3, "atr_filter_multiple": 0.2}
    )
    block = cast(EntryTrigger, defn.build(params))

    up_entries = block.entries(context(_uptrend_series_bars()))
    assert len(where(up_entries.long)) >= 1
    assert len(where(up_entries.short)) == 0

    down_entries = block.entries(context(_downtrend_series_bars()))
    assert len(where(down_entries.short)) >= 1
    assert len(where(down_entries.long)) == 0


# --- 3. zone_bounce ------------------------------------------------------------------


def test_zone_bounce_fires_long_on_bullish_rejection_at_support_zone() -> None:
    # Build two confirmed swing lows near 100.0 so a support zone clusters at ~100.0,
    # then print a bullish rejection hammer touching 100.0 and closing in upper half.
    rows: list[tuple[float, float, float, float]] = [
        (104.0, 105.0, 103.5, 104.5),  # warm-up bars so ATR(3) is finite before swing #1
        (104.5, 105.5, 104.0, 104.2),
        (104.2, 105.0, 103.5, 104.0),
        (104.0, 105.0, 103.0, 103.5),
        (103.5, 104.0, 101.5, 102.0),
        (102.0, 102.5, 100.0, 101.0),  # swing low #1 at 100.0 (idx 5, confirmed idx 7)
        (101.0, 103.0, 101.0, 102.5),
        (102.5, 104.5, 102.0, 104.0),
        (104.0, 106.0, 103.5, 105.0),  # swing high
        (105.0, 105.5, 103.0, 103.5),
        (103.5, 104.0, 101.0, 101.5),
        (101.5, 102.0, 100.1, 101.2),  # swing low #2 at 100.1 (idx 11, confirmed idx 13)
        (101.2, 103.5, 101.0, 103.0),
        (103.0, 105.0, 102.5, 104.5),  # zone [100.0, 100.1] now confirmed!
        (104.5, 105.0, 102.5, 103.0),
        # Bullish rejection bar at support zone: open 103, low dips to 100.0, closes at 103.2
        (103.0, 103.5, 100.0, 103.2),
    ]
    bars = bars_from_ohlc(rows, spread=0.01)
    defn = BLOCKS["zone_bounce"]
    block = cast(
        EntryTrigger,
        defn.build(
            defn.params.model_validate(
                {
                    "swing_window": 2,
                    "atr_period": 3,
                    "cluster_atr_multiple": 0.5,
                    "zone_tolerance_atr": 0.3,
                    "min_wick_ratio": 0.35,
                }
            )
        ),
    )
    out = block.entries(context(bars))
    assert out.long[-1], f"expected long zone_bounce on final rejection bar, got {where(out.long)}"
    assert not out.short[-1]


# --- 4. zone_stop --------------------------------------------------------------------


def test_zone_stop_always_returns_valid_protective_stop_with_fallback() -> None:
    bars = _bars_with_varying_volume(120, seed=7)
    defn = BLOCKS["zone_stop"]
    block = cast(StopRule, defn.build(defn.params()))
    prepared = block.prepare(context(bars))

    for i in range(len(bars)):
        entry = float(bars["bid_close"].iloc[i])
        long_stop = prepared.initial_stop(i, Side.BUY, entry)
        short_stop = prepared.initial_stop(i, Side.SELL, entry)
        assert np.isfinite(long_stop), f"non-finite long stop at bar {i}"
        assert np.isfinite(short_stop), f"non-finite short stop at bar {i}"
        assert long_stop < entry, f"long stop {long_stop} >= entry {entry} at bar {i}"
        assert short_stop > entry, f"short stop {short_stop} <= entry {entry} at bar {i}"


# --- 5. zone_target ------------------------------------------------------------------


def test_zone_target_always_returns_profitable_target_respecting_min_rr() -> None:
    bars = _bars_with_varying_volume(120, seed=9)
    defn = BLOCKS["zone_target"]
    params = defn.params.model_validate({"min_rr": 1.5, "fallback_rr": 2.0})
    block = cast(ExitRule, defn.build(params))
    prepared = block.prepare(context(bars))

    i = 80
    entry = float(bars["bid_close"].iloc[i])
    risk = 1.0
    long_tr = trade(Side.BUY, entry_price=entry, risk=risk, entry_index=i - 2)
    short_tr = trade(Side.SELL, entry_price=entry, risk=risk, entry_index=i - 2)

    long_ins = prepared.on_close(i, long_tr)
    short_ins = prepared.on_close(i, short_tr)
    assert long_ins.close or (
        long_ins.target is not None and long_ins.target >= entry + 1.5 * risk - 1e-9
    )
    assert short_ins.close or (
        short_ins.target is not None and short_ins.target <= entry - 1.5 * risk + 1e-9
    )


# --- 6. volume_breakout --------------------------------------------------------------


def test_volume_breakout_requires_both_price_breakout_and_volume_expansion() -> None:
    closes = [100.0] * 20 + [102.0, 103.0]
    bars = bars_from_closes(closes, wick=0.2, spread=0.01, volume=100.0)
    # Bar 20 breaks 20-bar high with normal volume (100.0) -> must NOT fire.
    # Bar 21 breaks 20-bar high with 2.0x volume (200.0) -> MUST fire long.
    bars = bars.copy()
    vol = bars["volume"].to_numpy(dtype=np.float64, copy=True)
    vol[21] = 200.0
    bars["volume"] = vol

    defn = BLOCKS["volume_breakout"]
    block = cast(
        EntryTrigger,
        defn.build(defn.params.model_validate({"period": 20, "volume_multiple": 1.5})),
    )
    out = block.entries(context(bars))
    assert not out.long[20]
    assert out.long[21]
    assert not out.short.any()


# --- 7. crowding_filter --------------------------------------------------------------


def test_crowding_filter_passes_through_when_columns_absent() -> None:
    bars = _bars_with_varying_volume(40, seed=1)
    defn = BLOCKS["crowding_filter"]
    block = cast(Filter, defn.build(defn.params()))
    perm = block.permits(context(bars))
    assert perm.long.all()
    assert perm.short.all()


def test_crowding_filter_blocks_crowded_longs_and_shorts_when_columns_present() -> None:
    bars = bars_from_closes([100.0 + i * 0.5 for i in range(30)], wick=0.1, spread=0.01).copy()
    funding = np.zeros(len(bars), dtype=np.float64)
    oi = np.full(len(bars), 1000.0, dtype=np.float64)
    # Bar 25: high positive funding (crowded longs + rising OI & price -> squeeze risk)
    funding[25] = 0.0010
    oi[25] = 1200.0
    # Bar 27: negative funding (crowded shorts)
    funding[27] = -0.0010
    bars["funding_rate"] = funding
    bars["open_interest"] = oi

    defn = BLOCKS["crowding_filter"]
    block = cast(Filter, defn.build(defn.params()))
    perm = block.permits(context(bars))

    assert perm.long[10] and perm.short[10]
    assert not perm.long[25] and perm.short[25]
    assert perm.long[27] and not perm.short[27]


def test_crowding_filter_blocks_leveraged_squeeze_independently_of_crowded_funding() -> None:
    """OI + price surge with positive (non-extreme) funding still triggers squeeze_risk."""
    bars = bars_from_closes([100.0 + i * 0.5 for i in range(30)], wick=0.1, spread=0.01).copy()
    funding = np.full(len(bars), 0.0002, dtype=np.float64)  # positive, below 0.0005 threshold
    oi = np.full(len(bars), 1000.0, dtype=np.float64)
    # Bar 26: OI surges +15% over lookback while price rose >2% -> leveraged squeeze risk
    oi[26] = 1150.0
    bars["funding_rate"] = funding
    bars["open_interest"] = oi

    defn = BLOCKS["crowding_filter"]
    block = cast(Filter, defn.build(defn.params()))
    perm = block.permits(context(bars))

    assert perm.long[10]
    assert not perm.long[26], "expected leveraged squeeze risk to block long independently"
    assert perm.short[26]


# --- Zero-lookahead causal perturbation tests for all 7 blocks -----------------------

NEW_BLOCKS: Sequence[str] = (
    "structure_trend",
    "bos_entry",
    "zone_bounce",
    "zone_stop",
    "zone_target",
    "volume_breakout",
    "crowding_filter",
)


@pytest.mark.parametrize("name", NEW_BLOCKS)
def test_causal_perturbation_zero_lookahead(name: str) -> None:
    """Perturbing bars strictly after index k must NEVER alter block output at 0..k."""
    bars = _bars_with_varying_volume(160, seed=42).copy()
    rng = np.random.default_rng(99)
    bars["funding_rate"] = rng.normal(0.0, 0.0006, len(bars))
    bars["open_interest"] = 1000.0 + np.cumsum(rng.normal(0.0, 20.0, len(bars)))

    defn = BLOCKS[name]
    block = defn.build(defn.params())
    cut_points = (20, 45, 80, 120)

    for k in cut_points:
        perturbed = _perturb_after(bars, k)
        ctx_orig = context(bars)
        ctx_pert = context(perturbed)

        if defn.kind == "entry":
            entry_blk = cast(EntryTrigger, block)
            e1 = entry_blk.entries(ctx_orig)
            e2 = entry_blk.entries(ctx_pert)
            np.testing.assert_array_equal(e1.long[: k + 1], e2.long[: k + 1])
            np.testing.assert_array_equal(e1.short[: k + 1], e2.short[: k + 1])
        elif defn.kind == "filter":
            filter_blk = cast(Filter, block)
            p1 = filter_blk.permits(ctx_orig)
            p2 = filter_blk.permits(ctx_pert)
            np.testing.assert_array_equal(p1.long[: k + 1], p2.long[: k + 1])
            np.testing.assert_array_equal(p1.short[: k + 1], p2.short[: k + 1])
        elif defn.kind == "stop":
            stop_blk = cast(StopRule, block)
            s1 = stop_blk.prepare(ctx_orig)
            s2 = stop_blk.prepare(ctx_pert)
            entry = float(bars["bid_close"].iloc[k])
            for side in Side:
                assert s1.initial_stop(k, side, entry) == s2.initial_stop(k, side, entry)
        else:
            exit_blk = cast(ExitRule, block)
            x1 = exit_blk.prepare(ctx_orig)
            x2 = exit_blk.prepare(ctx_pert)
            entry = float(bars["bid_open"].iloc[k - 5])
            for side in Side:
                tr = TradeState(
                    side=side,
                    signal_index=k - 6,
                    entry_index=k - 5,
                    entry_price=entry,
                    initial_stop=entry - side.sign * 1.5,
                    stop=entry - side.sign * 1.5,
                    target=None,
                    best_price=entry + side.sign * 2.0,
                )
                assert x1.on_close(k, tr) == x2.on_close(k, tr)
