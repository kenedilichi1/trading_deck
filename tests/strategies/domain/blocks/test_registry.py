"""The registry: matches the PROMPT.md catalogue exactly, and no block reads the future."""

import functools
import re
import typing
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest
from pydantic import BaseModel, ValidationError

from desk.market_data.domain.bar import Timeframe
from desk.shared.domain.primitives import Side
from desk.strategies.domain.blocks.base import (
    BlockDefinition,
    BlockKind,
    BlockParams,
    Entries,
    EntryTrigger,
    ExitRule,
    Filter,
    MarketContext,
    StopRule,
    TradeState,
)
from desk.strategies.domain.blocks.registry import BLOCKS, get_block
from tests.bar_fixtures import random_walk_bars
from tests.strategies.domain.blocks.block_fixtures import context

PROMPT = Path(__file__).parents[4] / "strategies" / "PROMPT.md"
KINDS: dict[str, BlockKind] = {
    "Entry triggers": "entry",
    "Filters": "filter",
    "Stop-loss": "stop",
    "Exits": "exit",
}
PIPE = "\x00"  # stands in for an escaped "\|" while splitting table cells


# --- the catalogue in strategies/PROMPT.md -------------------------------------------


class CatalogueBlock(BaseModel):
    name: str
    kind: BlockKind
    description: str
    defaults: dict[str, Any]
    options: dict[str, list[str]]


def parse_value(text: str) -> Any:
    text = text.strip()
    if text.startswith('"'):
        return text.strip('"')
    if text.startswith("["):
        return [item.strip() for item in text.strip("[]").split(",")]
    if text.lower() in ("true", "false"):
        return text.lower() == "true"
    for number in (int, float):
        try:
            return number(text)
        except ValueError:
            pass
    return text


def parse_params(cell: str) -> tuple[dict[str, Any], dict[str, list[str]]]:
    defaults: dict[str, Any] = {}
    options: dict[str, list[str]] = {}
    for name, raw in re.findall(r"`(\w+)` \(([^()]*)\)", cell):
        if PIPE in raw:  # "ema | sma, ema": the choices, then the default
            choices, default = raw.rsplit(",", 1)
            options[name] = [c.strip() for c in choices.split(PIPE)]
            raw = default
        defaults[name] = parse_value(raw)
    return defaults, options


def parse_catalogue() -> list[CatalogueBlock]:
    blocks: list[CatalogueBlock] = []
    kind: BlockKind | None = None
    for line in PROMPT.read_text().splitlines():
        if line.startswith("### "):
            heading = line[4:].split(" (")[0].strip()
            kind = KINDS.get(heading)
        elif kind is not None and line.startswith("| `"):
            cells = [c.strip() for c in line.replace("\\|", PIPE).strip("|").split("|")]
            name, description, params = cells
            defaults, options = parse_params(params)
            blocks.append(
                CatalogueBlock(
                    name=name.strip("`"),
                    kind=kind,
                    description=description.replace(PIPE, "\\|"),
                    defaults=defaults,
                    options=options,
                )
            )
    return blocks


CATALOGUE = parse_catalogue()


def normalise(value: Any) -> Any:
    return list(value) if isinstance(value, tuple) else value


def test_the_catalogue_parser_finds_all_35_blocks() -> None:
    kinds = [b.kind for b in CATALOGUE]
    counts = {k: kinds.count(k) for k in KINDS.values()}
    assert counts == {"entry": 12, "filter": 9, "stop": 5, "exit": 9}


def test_the_registry_has_exactly_the_catalogues_block_names_and_kinds() -> None:
    assert {b.name: b.kind for b in CATALOGUE} == {n: d.kind for n, d in BLOCKS.items()}


@pytest.mark.parametrize("entry", CATALOGUE, ids=lambda b: b.name)
def test_each_block_matches_its_catalogue_row(entry: CatalogueBlock) -> None:
    definition = BLOCKS[entry.name]
    assert definition.name == entry.name
    assert definition.description == entry.description
    fields = definition.params.model_fields
    assert list(fields) == list(entry.defaults)
    for name, default in entry.defaults.items():
        assert normalise(fields[name].default) == default, name
    for name, choices in entry.options.items():
        assert set(typing.get_args(fields[name].annotation)) == set(choices), name


# --- params models ------------------------------------------------------------------


@pytest.mark.parametrize("name", sorted(BLOCKS))
def test_params_reject_unknown_settings(name: str) -> None:
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        BLOCKS[name].params.model_validate({"not_a_param": 1})


@pytest.mark.parametrize("name", sorted(BLOCKS))
def test_params_are_frozen_and_default_constructible(name: str) -> None:
    params = BLOCKS[name].params()
    assert isinstance(params, BlockParams)
    for field in BLOCKS[name].params.model_fields:
        with pytest.raises(ValidationError):
            setattr(params, field, None)


PROTOCOL_METHOD: dict[BlockKind, str] = {
    "entry": "entries",
    "filter": "permits",
    "stop": "prepare",
    "exit": "prepare",
}


@pytest.mark.parametrize("name", sorted(BLOCKS))
def test_build_makes_a_block_of_the_right_kind(name: str) -> None:
    definition = BLOCKS[name]
    block = definition.build(definition.params())
    assert callable(getattr(block, PROTOCOL_METHOD[definition.kind]))


def test_build_rejects_another_blocks_params() -> None:
    with pytest.raises(TypeError, match="ma_cross"):
        BLOCKS["ma_cross"].build(BLOCKS["fixed_pips"].params())


def test_get_block_by_name() -> None:
    assert get_block("atr_stop") is BLOCKS["atr_stop"]
    with pytest.raises(KeyError, match="unknown building block 'nope'"):
        get_block("nope")


def test_requirements_and_what_entries_provide() -> None:
    requires = {n: set(d.requires) for n, d in BLOCKS.items() if d.requires}
    assert requires == {
        "channel_opposite": {"range_levels"},
        "opposite_signal": {"entry_signals"},
        "carry_filter": {"rate_differential"},
    }
    range_providers = {n for n, d in BLOCKS.items() if "range_levels" in d.provides}
    assert range_providers == {
        "channel_breakout",
        "range_breakout",
        "range_sweep",
        "volume_breakout",
    }
    for definition in BLOCKS.values():
        assert ("entry_signals" in definition.provides) == (definition.kind == "entry")
        assert "rate_differential" not in definition.provides


def test_time_of_day_blocks_are_marked_intraday_only() -> None:
    intraday = {n for n, d in BLOCKS.items() if d.intraday_only}
    assert intraday == {"range_breakout", "range_sweep", "session_window", "session_end"}


# --- no lookahead -------------------------------------------------------------------
# For random cut points t, a block computed on bars[:t+1] must give the values at 0..t
# that it gives on the full frame. Any use of bar t+1 or later breaks the equality.

N_BARS = 700
# Fixed points in and just after warm-up and the last bar, plus random ones.
_RANDOM_CUTS = np.random.default_rng(42).choice(N_BARS, size=36, replace=False).tolist()
CUTS = sorted({0, 1, 2, 7, 13, 27, N_BARS - 1, *_RANDOM_CUTS})
FULL = random_walk_bars(N_BARS, seed=3, volatility=0.0012).copy()
FULL["volume"] = np.random.default_rng(7).lognormal(mean=4.5, sigma=0.7, size=N_BARS)
RATES = np.random.default_rng(5).normal(0.0, 1.0, N_BARS)


def context_up_to(t: int, provider: str = "channel_breakout") -> MarketContext:
    """The context a strategy would see at the close of bar t, with a breakout entry
    supplying entry signals and range levels, and random rate differentials."""
    bars = FULL.iloc[: t + 1]
    definition = BLOCKS[provider]
    entry = typing.cast(EntryTrigger, definition.build(definition.params()))
    entries = entry.entries(context(bars))
    return context(bars, entries=entries, rate_differential=RATES[: t + 1])


@functools.cache
def full_context(provider: str = "channel_breakout") -> MarketContext:
    return context_up_to(N_BARS - 1, provider)


def built(definition: BlockDefinition) -> Any:
    return definition.build(definition.params())


def assert_same_prefix(prefix: np.ndarray[Any, Any], full: np.ndarray[Any, Any]) -> None:
    np.testing.assert_array_equal(prefix, full[: len(prefix)])


def entry_values(block: EntryTrigger, ctx: MarketContext) -> list[np.ndarray[Any, Any]]:
    out: Entries = block.entries(ctx)
    levels = [x for x in (out.range_high, out.range_low) if x is not None]
    return [out.long, out.short, *levels]


def filter_values(block: Filter, ctx: MarketContext) -> list[np.ndarray[Any, Any]]:
    out = block.permits(ctx)
    return [out.long, out.short]


def stop_values(block: StopRule, ctx: MarketContext, t: int) -> list[float]:
    prepared = block.prepare(ctx)
    entry = float(FULL["bid_close"].iloc[t])
    return [prepared.initial_stop(t, side, entry) for side in Side]


def trade_at(t: int, side: Side) -> TradeState:
    """A fixed trade that entered 25 bars before t (or at bar 0)."""
    entry_index = max(t - 25, 0)
    entry = float(FULL["bid_open"].iloc[entry_index])
    stop = entry - side.sign * 0.002
    return TradeState(
        side=side,
        signal_index=max(entry_index - 1, 0),
        entry_index=entry_index,
        entry_price=entry,
        initial_stop=stop,
        stop=stop,
        target=None,
        best_price=entry + side.sign * 0.004,
    )


def exit_values(block: ExitRule, ctx: MarketContext, t: int) -> list[object]:
    prepared = block.prepare(ctx)
    return [prepared.on_close(t, trade_at(t, side)) for side in Side]


def values_at(definition: BlockDefinition, ctx: MarketContext, t: int) -> list[Any]:
    block = built(definition)
    if definition.kind == "entry":
        return entry_values(block, ctx)
    if definition.kind == "filter":
        return filter_values(block, ctx)
    if definition.kind == "stop":
        return stop_values(block, ctx, t)
    return exit_values(block, ctx, t)


@pytest.mark.parametrize("name", sorted(BLOCKS))
def test_no_lookahead(name: str) -> None:
    definition = BLOCKS[name]
    for t in CUTS:
        prefix = values_at(definition, context_up_to(t), t)
        full = values_at(definition, full_context(), t)
        if definition.kind in ("entry", "filter"):
            for p, f in zip(prefix, full, strict=True):
                assert_same_prefix(p, f)
        else:
            np.testing.assert_equal(prefix, full, err_msg=f"{name} differs at t={t}")


@pytest.mark.parametrize("name", sorted(BLOCKS))
def test_the_no_lookahead_frame_exercises_every_block(name: str) -> None:
    """Guards the property test against passing vacuously (all False / NaN / no change)."""
    definition = BLOCKS[name]
    if definition.kind in ("entry", "filter"):
        arrays = values_at(definition, full_context(), N_BARS - 1)[:2]
        assert any(a.any() for a in arrays)
    elif definition.kind == "stop":
        assert any(np.isfinite(values_at(definition, full_context(), t)).all() for t in CUTS)
    else:
        prepared = typing.cast(ExitRule, built(definition)).prepare(full_context())
        results = [prepared.on_close(t, trade_at(t, side)) for t in range(N_BARS) for side in Side]
        assert any(r.close or r.stop is not None or r.target is not None for r in results)


RANGE_PROVIDERS = sorted(n for n, d in BLOCKS.items() if "range_levels" in d.provides)


@pytest.mark.parametrize("provider", RANGE_PROVIDERS)
def test_channel_opposite_has_no_lookahead_with_each_range_provider(provider: str) -> None:
    definition = BLOCKS["channel_opposite"]
    finite = 0
    for t in CUTS:
        prefix = values_at(definition, context_up_to(t, provider), t)
        full = values_at(definition, full_context(provider), t)
        np.testing.assert_equal(prefix, full, err_msg=f"{provider} differs at t={t}")
        finite += bool(np.isfinite(full).all())
    assert finite > len(CUTS) // 4  # the levels exist at many cuts: not passing vacuously


def test_cut_points_cover_warm_up_and_the_end() -> None:
    assert min(CUTS) < 20
    assert max(CUTS) > N_BARS - 50
    assert isinstance(FULL.index, pd.DatetimeIndex)
    assert full_context().timeframe is Timeframe.H1


# --- lookback: how much history a block needs (feeds StrategySession.warmup_bars) -------------


@pytest.mark.parametrize("timeframe", list(Timeframe))
@pytest.mark.parametrize("name", sorted(BLOCKS))
def test_every_block_reports_a_lookback_in_bars(name: str, timeframe: Timeframe) -> None:
    definition = BLOCKS[name]
    assert definition.lookback is not None, f"{name} has no lookback"
    bars = definition.lookback(definition.params.model_validate({}), timeframe)
    assert isinstance(bars, int)
    assert bars >= 0


def test_lookback_follows_the_blocks_settings() -> None:
    ma_cross, channel = BLOCKS["ma_cross"], BLOCKS["channel_breakout"]
    assert ma_cross.lookback is not None and channel.lookback is not None
    slow_sma = ma_cross.params.model_validate({"fast": 10, "slow": 100, "ma_type": "sma"})
    slow_ema = ma_cross.params.model_validate({"fast": 10, "slow": 100, "ma_type": "ema"})
    assert ma_cross.lookback(slow_sma, Timeframe.H1) >= 100
    # An EMA never forgets its seed completely, so it needs more history than an SMA.
    assert ma_cross.lookback(slow_ema, Timeframe.H1) > ma_cross.lookback(slow_sma, Timeframe.H1)
    assert channel.lookback(channel.params.model_validate({"lookback": 55}), Timeframe.D1) >= 56


def test_the_range_breakout_needs_a_whole_day_of_bars() -> None:
    definition = BLOCKS["range_breakout"]
    assert definition.lookback is not None
    assert definition.lookback(definition.params.model_validate({}), Timeframe.M15) == 96
    assert definition.lookback(definition.params.model_validate({}), Timeframe.H1) == 24
