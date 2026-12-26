"""Tests for strategy-aware chart overlay builder."""

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from desk.entrypoints.api.chart_overlays import build_strategy_overlays
from desk.strategies.domain.spec import StrategySpec
from desk.strategies.infrastructure.spec_file import load_spec_file

BASELINES = Path(__file__).resolve().parents[3] / "strategies" / "baselines"


def _sample_frame(n: int = 260, freq: str = "h") -> pd.DataFrame:
    idx = pd.date_range("2026-01-01", periods=n, freq=freq, tz="UTC")
    base = 1.10 + np.cumsum(np.sin(np.linspace(0, 12, n)) * 0.0005)
    return pd.DataFrame(
        {
            "bid_open": base,
            "bid_high": base + 0.0008,
            "bid_low": base - 0.0008,
            "bid_close": base + 0.0002,
            "volume": np.full(n, 100),
        },
        index=idx,
    )


@pytest.mark.parametrize(
    ("filename", "expected_ids"),
    [
        ("ema_crossover.yaml", {"ema_20", "ema_50", "sma_200"}),
        ("bollinger_reversion.yaml", {"bb_upper_20", "bb_mid_20", "bb_lower_20"}),
        ("turtle_breakout.yaml", {"donchian_hi_20", "donchian_lo_20", "exit_ch_hi_10"}),
        ("daily_trend_carry.yaml", {"sma_200"}),
    ],
)
def test_baseline_overlays_emit_expected_series(filename: str, expected_ids: set[str]) -> None:
    spec = StrategySpec.model_validate(load_spec_file(BASELINES / filename))
    overlays = build_strategy_overlays(spec, _sample_frame(260), tail=100)
    ids = {o.id for o in overlays}
    assert expected_ids.issubset(ids)
    for o in overlays:
        assert 0 < len(o.points) <= 100


def test_london_breakout_emits_asian_range_lines() -> None:
    spec = StrategySpec.model_validate(load_spec_file(BASELINES / "london_breakout.yaml"))
    overlays = build_strategy_overlays(spec, _sample_frame(120, freq="15min"), tail=80)
    ids = {o.id for o in overlays}
    assert {"range_high", "range_low"} == ids
    hi = next(o for o in overlays if o.id == "range_high")
    lo = next(o for o in overlays if o.id == "range_low")
    assert all(p.value > 0 for p in hi.points)
    assert all(p.value > 0 for p in lo.points)


def test_empty_frame_returns_no_overlays() -> None:
    spec = StrategySpec.model_validate(load_spec_file(BASELINES / "ema_crossover.yaml"))
    assert build_strategy_overlays(spec, pd.DataFrame()) == ()


@pytest.mark.parametrize("filename", ["turtle_soup.yaml", "turtle_soup_plus_one.yaml"])
def test_turtle_soup_overlays_emit_donchian_channel(filename: str) -> None:
    inbox = Path(__file__).resolve().parents[3] / "strategies" / "inbox"
    spec = StrategySpec.model_validate(load_spec_file(inbox / filename))
    overlays = build_strategy_overlays(spec, _sample_frame(120), tail=80)
    ids = {o.id for o in overlays}
    assert {"donchian_hi_20", "donchian_lo_20"} == ids
    for o in overlays:
        assert 0 < len(o.points) <= 80


def test_build_indicator_overlays_mix_and_match() -> None:
    from desk.entrypoints.api.chart_overlays import build_indicator_overlays

    overlays = build_indicator_overlays(
        ["ema_20", "ema_50", "sma_200", "bollinger", "donchian_20"],
        _sample_frame(260),
        tail=100,
    )
    ids = {o.id for o in overlays}
    assert {
        "ind_ema_20",
        "ind_ema_50",
        "ind_sma_200",
        "ind_bb_upper",
        "ind_bb_mid",
        "ind_bb_lower",
        "ind_donchian_hi_20",
        "ind_donchian_lo_20",
    } == ids
