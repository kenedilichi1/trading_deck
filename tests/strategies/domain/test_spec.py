import copy
import dataclasses
from typing import Any

import pytest

from desk.market_data.domain.bar import Timeframe
from desk.market_data.domain.instrument import CRYPTO_INSTRUMENTS
from desk.strategies.domain.blocks.registry import BLOCKS
from desk.strategies.domain.spec import (
    InvalidSpec,
    StrategySpec,
    build_strategy,
    check_spec,
    validate_spec,
)
from tests.fake_blocks import FAKE_REGISTRY, DistanceStop, MaCrossParams, SmaCrossEntry


def valid_raw() -> dict[str, Any]:
    """PROMPT.md's example config."""
    return {
        "name": "ema_cross_trend",
        "version": 1,
        "source": "example",
        "pairs": ["EURUSD"],
        "timeframe": "H4",
        "direction": "both",
        "entry": {"block": "ma_cross", "params": {"fast": 20, "slow": 50, "ma_type": "ema"}},
        "filters": [
            {"block": "trend_filter", "params": {"period": 200, "ma_type": "sma"}},
        ],
        "stop": {"block": "atr_stop", "params": {"period": 14, "multiple": 2.0}},
        "exits": [{"block": "opposite_signal", "params": {}}],
        "tunable": {
            "entry.params.fast": [10, 30],
            "entry.params.slow": [40, 100],
            "stop.params.multiple": [1.5, 3.0],
        },
        "missing_blocks": [],
    }


def errors_for(raw: Any) -> list[str]:
    return list(validate_spec(raw, FAKE_REGISTRY).errors)


def test_prompt_example_is_valid() -> None:
    report = validate_spec(valid_raw(), FAKE_REGISTRY)
    assert report.ok, report.errors
    assert report.errors == ()
    assert report.warnings == ()
    assert report.unmet_data == ()
    assert report.spec is not None
    assert report.spec.name == "ema_cross_trend"
    assert report.spec.timeframe is Timeframe.H4
    assert report.spec.pairs == ("EURUSD",)


def test_spec_model_is_frozen() -> None:
    spec = StrategySpec.model_validate(valid_raw())
    with pytest.raises(ValueError):
        spec.name = "other"  # type: ignore[misc]


def test_top_level_must_be_a_mapping() -> None:
    assert errors_for(None) == ["the spec must be a mapping of settings, got NoneType"]
    assert errors_for(["a"]) == ["the spec must be a mapping of settings, got list"]


@pytest.mark.parametrize(
    ("field", "value", "expected"),
    [
        ("timeframe", "H2", "timeframe"),
        ("direction", "sideways", "direction"),
        ("name", "Bad Name", "name"),
        ("name", "../escape", "name"),
        ("version", 0, "version"),
        ("pairs", [], "pairs"),
        ("exits", [], "exits"),
        ("surprise", 1, "surprise"),
    ],
)
def test_structural_errors_name_the_field(field: str, value: object, expected: str) -> None:
    raw = valid_raw()
    raw[field] = value
    errors = errors_for(raw)
    assert len(errors) == 1
    assert errors[0].startswith(expected + ":"), errors


def test_missing_required_field() -> None:
    raw = valid_raw()
    del raw["stop"]
    assert errors_for(raw) == ["stop: Field required"]


def test_empty_filters_and_params_may_be_null() -> None:
    raw = valid_raw()
    raw["filters"] = None
    raw["exits"] = [{"block": "opposite_signal", "params": None}]
    raw["missing_blocks"] = None
    report = validate_spec(raw, FAKE_REGISTRY)
    assert report.ok, report.errors
    assert report.spec is not None
    assert report.spec.filters == ()


def test_unknown_block() -> None:
    raw = valid_raw()
    raw["filters"][0]["block"] = "moon_phase"
    assert errors_for(raw) == ["filters.0: unknown block 'moon_phase'"]


@pytest.mark.parametrize(
    ("slot", "block", "message"),
    [
        ("entry", "atr_stop", "entry: 'atr_stop' is a stop, not an entry"),
        ("stop", "ma_cross", "stop: 'ma_cross' is an entry, not a stop"),
    ],
)
def test_block_of_the_wrong_kind(slot: str, block: str, message: str) -> None:
    raw = valid_raw()
    raw[slot] = {"block": block, "params": {}}
    assert message in errors_for(raw)


def test_wrong_kind_in_lists() -> None:
    raw = valid_raw()
    raw["filters"] = [{"block": "time_stop", "params": {}}]
    raw["exits"] = [{"block": "trend_filter", "params": {}}]
    errors = errors_for(raw)
    assert "filters.0: 'time_stop' is an exit, not a filter" in errors
    assert "exits.0: 'trend_filter' is a filter, not an exit" in errors


def test_params_must_pass_the_block_params_model() -> None:
    raw = valid_raw()
    raw["entry"]["params"] = {"fast": "quick", "slow": 50, "colour": "red"}
    errors = errors_for(raw)
    assert any(e.startswith("entry.params.fast:") for e in errors), errors
    assert any(e.startswith("entry.params.colour:") for e in errors), errors


def test_unknown_pair() -> None:
    raw = valid_raw()
    raw["pairs"] = ["EURUSD", "XAUUSD"]
    assert errors_for(raw) == [
        "pairs: unknown pair 'XAUUSD' (known: AUDUSD, EURUSD, GBPUSD, USDJPY)"
    ]


def test_duplicate_pair() -> None:
    raw = valid_raw()
    raw["pairs"] = ["EURUSD", "EURUSD"]
    assert errors_for(raw) == ["pairs: 'EURUSD' is listed twice"]


# --- tunables ---------------------------------------------------------------------------


@pytest.mark.parametrize("count", [0, 5])
def test_one_to_four_tunables(count: int) -> None:
    raw = valid_raw()
    paths = [
        "entry.params.fast",
        "entry.params.slow",
        "stop.params.multiple",
        "stop.params.period",
        "filters.0.params.period",
    ]
    ranges: dict[str, list[float]] = {"entry.params.fast": [10, 30], "entry.params.slow": [40, 100]}
    ranges |= {"stop.params.multiple": [1.5, 3.0], "stop.params.period": [10, 20]}
    ranges |= {"filters.0.params.period": [100, 250]}
    raw["tunable"] = {p: ranges[p] for p in paths[:count]}
    assert errors_for(raw) == [f"tunable: needs 1 to 4 settings, found {count}"]


def test_tunable_paths_into_lists_resolve() -> None:
    raw = valid_raw()
    raw["exits"] = [{"block": "time_stop", "params": {"bars": 20}}]
    raw["tunable"] = {"exits.0.params.bars": [10, 40], "filters.0.params.period": [100, 250]}
    assert errors_for(raw) == []


def test_tunable_default_param_counts_as_configured_value() -> None:
    raw = valid_raw()
    raw["entry"]["params"] = {}
    raw["tunable"] = {"entry.params.fast": [10, 30]}  # default fast is 20
    assert errors_for(raw) == []


@pytest.mark.parametrize(
    ("path", "bounds", "message"),
    [
        ("entry.fast", [10, 30], "tunable: 'entry.fast' is not a param path"),
        ("entry.params.speed", [10, 30], "tunable: 'entry.params.speed': ma_cross has no param"),
        ("filters.3.params.period", [1, 2], "tunable: 'filters.3.params.period': no filters.3"),
        ("exits.x.params.bars", [1, 2], "tunable: 'exits.x.params.bars' is not a param path"),
        ("entry.params.ma_type", [1, 2], "tunable: 'entry.params.ma_type' is not numeric"),
        ("entry.params.fast", [30, 10], "tunable: 'entry.params.fast': low 30 must be below"),
        ("entry.params.fast", [10, 10], "tunable: 'entry.params.fast': low 10 must be below"),
        ("entry.params.fast", [25, 40], "tunable: 'entry.params.fast': value 20 is outside"),
        ("entry.params.fast", [10.5, 30], "tunable: 'entry.params.fast': low 10.5 is not valid"),
    ],
)
def test_bad_tunables(path: str, bounds: list[float], message: str) -> None:
    raw = valid_raw()
    raw["tunable"] = {path: bounds}
    errors = errors_for(raw)
    assert len(errors) == 1, errors
    assert errors[0].startswith(message), errors


def test_tunable_bounds_must_be_two_numbers() -> None:
    raw = valid_raw()
    raw["tunable"] = {"entry.params.fast": [10, 20, 30]}
    assert errors_for(raw)[0].startswith("tunable.entry.params.fast:")
    raw["tunable"] = {"entry.params.fast": [True, 30]}
    assert errors_for(raw)[0].startswith("tunable.entry.params.fast.0:")


# --- requirements -----------------------------------------------------------------------


def london(entry: str) -> dict[str, Any]:
    raw = valid_raw()
    raw["entry"] = {"block": entry, "params": {}}
    raw["stop"] = {"block": "channel_opposite", "params": {"buffer_pips": 2}}
    raw["tunable"] = {"stop.params.buffer_pips": [0, 5]}
    return raw


@pytest.mark.parametrize("entry", ["channel_breakout", "range_breakout"])
def test_range_levels_met_by_entries_that_provide_them(entry: str) -> None:
    assert errors_for(london(entry)) == []


def test_range_levels_unmet() -> None:
    assert errors_for(london("ma_cross")) == [
        "stop: 'channel_opposite' needs range_levels, which the entry 'ma_cross' does not provide"
    ]


def test_requirements_come_from_the_entry_provides_field() -> None:
    registry = dict(FAKE_REGISTRY)
    registry["ma_cross"] = dataclasses.replace(
        registry["ma_cross"], provides=frozenset({"entry_signals", "range_levels"})
    )
    registry["channel_breakout"] = dataclasses.replace(
        registry["channel_breakout"], provides=frozenset()
    )
    assert validate_spec(london("ma_cross"), registry).errors == ()
    raw = london("channel_breakout")
    raw["exits"] = [{"block": "opposite_signal", "params": {}}]
    assert validate_spec(raw, registry).errors == (
        "stop: 'channel_opposite' needs range_levels,"
        " which the entry 'channel_breakout' does not provide",
        "exits.0: 'opposite_signal' needs entry_signals,"
        " which the entry 'channel_breakout' does not provide",
    )


def test_requirements_are_not_checked_against_an_unknown_entry() -> None:
    raw = london("nope")
    assert errors_for(raw) == ["entry: unknown block 'nope'"]


def test_rate_differential_is_a_warning_and_an_unmet_data_need() -> None:
    raw = valid_raw()
    raw["filters"] = [{"block": "carry_filter", "params": {"min_diff_pct": 0.0}}]
    report = validate_spec(raw, FAKE_REGISTRY)
    assert report.ok, report.errors
    assert report.unmet_data == ("rate_differential",)
    assert report.warnings == (
        "filters.0: 'carry_filter' needs rate_differential data, "
        "which is not available yet (M4); backtests skip this strategy",
    )


def test_missing_blocks_are_echoed() -> None:
    raw = valid_raw()
    raw["missing_blocks"] = ["volume_spike: entry needs tick volume > 2x 20-bar average"]
    report = validate_spec(raw, FAKE_REGISTRY)
    assert report.ok
    assert report.missing_blocks == ("volume_spike: entry needs tick volume > 2x 20-bar average",)


def test_missing_blocks_echoed_even_when_invalid() -> None:
    raw = valid_raw()
    raw["timeframe"] = "W1"
    raw["missing_blocks"] = ["weekly bars"]
    report = validate_spec(raw, FAKE_REGISTRY)
    assert not report.ok
    assert report.spec is None
    assert report.missing_blocks == ("weekly bars",)


def test_errors_are_collected_not_stopped_at_the_first() -> None:
    raw = valid_raw()
    raw["pairs"] = ["XAUUSD"]
    raw["entry"]["block"] = "nope"
    raw["exits"][0]["block"] = "nope_either"
    assert len(errors_for(raw)) == 3


def test_validation_does_not_mutate_input() -> None:
    raw = valid_raw()
    before = copy.deepcopy(raw)
    validate_spec(raw, FAKE_REGISTRY)
    assert raw == before


# --- building runnable blocks -----------------------------------------------------------


def test_build_strategy_instantiates_blocks_in_order() -> None:
    raw = valid_raw()
    raw["exits"] = [
        {"block": "opposite_signal", "params": {}},
        {"block": "time_stop", "params": {"bars": 5}},
    ]
    spec = StrategySpec.model_validate(raw)
    strategy = build_strategy(spec, FAKE_REGISTRY)
    assert strategy.spec is spec
    assert strategy.entry == SmaCrossEntry(20)
    assert len(strategy.filters) == 1
    assert strategy.stop == DistanceStop(2.0 * 0.0010)
    assert len(strategy.exits) == 2
    assert strategy.exit_names == ("opposite_signal", "time_stop")


def test_build_strategy_applies_param_defaults() -> None:
    raw = valid_raw()
    raw["entry"]["params"] = {"slow": 60}
    spec = StrategySpec.model_validate(raw)
    params = spec.block_params("entry", FAKE_REGISTRY)
    assert params == MaCrossParams(fast=20, slow=60, ma_type="ema")


def test_build_strategy_refuses_an_invalid_spec() -> None:
    raw = valid_raw()
    raw["entry"]["block"] = "nope"
    spec = StrategySpec.model_validate(raw)
    with pytest.raises(InvalidSpec, match="entry: unknown block 'nope'"):
        build_strategy(spec, FAKE_REGISTRY)


def test_build_strategy_default_instruments_rejects_crypto_pair() -> None:
    raw = valid_raw()
    raw["pairs"] = ["BTCUSDT"]
    spec = StrategySpec.model_validate(raw)
    with pytest.raises(InvalidSpec, match="unknown pair 'BTCUSDT'"):
        build_strategy(spec, BLOCKS)


def test_build_strategy_accepts_explicit_crypto_instruments() -> None:
    raw = valid_raw()
    raw["pairs"] = ["BTCUSDT"]
    spec = StrategySpec.model_validate(raw)
    strategy = build_strategy(spec, BLOCKS, instruments=CRYPTO_INSTRUMENTS)
    assert strategy.spec is spec
    assert strategy.spec.pairs == ("BTCUSDT",)


def test_check_spec_validates_a_parsed_spec() -> None:
    raw = valid_raw()
    raw["filters"] = [{"block": "carry_filter", "params": {}}]
    spec = StrategySpec.model_validate(raw)
    report = check_spec(spec, FAKE_REGISTRY)
    assert report.ok
    assert report.spec is spec
    assert report.unmet_data == ("rate_differential",)
    raw["entry"]["block"] = "nope"
    assert check_spec(StrategySpec.model_validate(raw), FAKE_REGISTRY).errors == (
        "entry: unknown block 'nope'",
    )


# --- time-of-day blocks are intraday only ---------------------------------------------------


def intraday_raw(timeframe: str) -> dict[str, Any]:
    """A spec using all three time-of-day blocks, validated against the real catalogue."""
    raw = valid_raw()
    raw["timeframe"] = timeframe
    raw["entry"] = {"block": "range_breakout", "params": {"range_end": "07:00"}}
    raw["filters"] = [{"block": "session_window", "params": {"start": "07:00", "end": "16:00"}}]
    raw["stop"] = {"block": "channel_opposite", "params": {}}
    raw["exits"] = [{"block": "session_end", "params": {"time": "16:00"}}]
    raw["tunable"] = {"entry.params.buffer_pips": [0, 5]}
    return raw


@pytest.mark.parametrize("timeframe", ["M15", "H1"])
def test_time_of_day_blocks_are_fine_intraday(timeframe: str) -> None:
    report = validate_spec(intraday_raw(timeframe), BLOCKS)
    assert report.ok, report.errors


def test_a_time_given_as_a_number_gets_a_hint_to_quote_it() -> None:
    # What YAML makes of unquoted 07:00, 16:00 and 22:30.
    raw = intraday_raw("M15")
    raw["filters"][0]["params"] = {"start": 420, "end": 960}
    raw["exits"][0]["params"] = {"time": 1350}
    errors = validate_spec(raw, BLOCKS).errors
    assert [e.split(":")[0] for e in errors] == [
        "filters.0.params.start",
        "filters.0.params.end",
        "exits.0.params.time",
    ]
    for error in errors:
        assert "quote times, e.g. '16:00'" in error


@pytest.mark.parametrize("timeframe", ["H4", "D1"])
def test_time_of_day_blocks_on_h4_or_d1_are_errors(timeframe: str) -> None:
    report = validate_spec(intraday_raw(timeframe), BLOCKS)
    assert list(report.errors) == [
        f"{slot}: {block!r} works with times of day, so it needs an intraday timeframe"
        f" (M15 or H1), not {timeframe}"
        for slot, block in (
            ("entry", "range_breakout"),
            ("filters.0", "session_window"),
            ("exits.0", "session_end"),
        )
    ]
