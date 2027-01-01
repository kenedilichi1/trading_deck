"""Strategy specs: the YAML config format of strategies/PROMPT.md, its validator, and the
assembly of a valid spec into runnable building blocks.

The block registry is a parameter everywhere (`Mapping[str, BlockDefinition]`), so the
validator works with the real catalogue and with test fakes alike.

How block requirements are met: a filter, stop or exit `requires` something, and the spec's
entry trigger declares what it `provides` (every entry provides `entry_signals`; the breakout
entries also provide `range_levels`). A requirement the entry doesn't provide is an error.
`rate_differential` comes from market data, not a block; no rate data exists until M4, so it
is reported as an unmet data need (a warning, not an error) and backtests skip the strategy.
"""

import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Annotated, Any, Final, Literal, cast

from pydantic import BeforeValidator, Field, ValidationError, field_validator

from desk.market_data.domain.bar import Timeframe
from desk.market_data.domain.instrument import INSTRUMENTS, Instrument
from desk.shared.domain.record import Record
from desk.strategies.domain.blocks.base import (
    BlockDefinition,
    BlockKind,
    BlockParams,
    EntryTrigger,
    ExitRule,
    Filter,
    StopRule,
)

DATA_NOT_AVAILABLE_YET: Final = frozenset({"rate_differential"})
INTRADAY: Final = (Timeframe.M15, Timeframe.H1)
MAX_TUNABLES: Final = 4

Direction = Literal["long", "short", "both"]

_SLOT_KIND: Final[dict[str, BlockKind]] = {
    "entry": "entry",
    "filters": "filter",
    "stop": "stop",
    "exits": "exit",
}
_KIND_NOUN: Final[dict[BlockKind, str]] = {
    "entry": "an entry",
    "filter": "a filter",
    "stop": "a stop",
    "exit": "an exit",
}
_TUNABLE_PATH: Final = re.compile(
    r"^(?:(?P<single>entry|stop)|(?P<list>filters|exits)\.(?P<index>\d+))\.params\.(?P<param>\w+)$"
)


class InvalidSpec(ValueError):
    pass


def _none_to_empty(value: object) -> object:
    return () if value is None else value


def _number(value: object) -> object:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ValueError(f"must be a number, got {value!r}")
    return value


Bound = Annotated[int | float, BeforeValidator(_number)]


class BlockRef(Record):
    block: str = Field(min_length=1)
    params: dict[str, Any] = Field(default_factory=dict)

    @field_validator("params", mode="before")
    @classmethod
    def _params_may_be_null(cls, value: object) -> object:
        return {} if value is None else value


class StrategySpec(Record):
    """A strategy config as written in strategies/inbox or strategies/baselines."""

    name: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    version: int = Field(ge=1)
    source: str
    pairs: tuple[str, ...] = Field(min_length=1)
    timeframe: Timeframe
    direction: Direction
    entry: BlockRef
    filters: tuple[BlockRef, ...] = ()
    stop: BlockRef
    exits: tuple[BlockRef, ...] = Field(min_length=1)
    tunable: dict[str, tuple[Bound, Bound]] = Field(default_factory=dict)
    missing_blocks: tuple[str, ...] = ()

    _empty_lists = field_validator("filters", "missing_blocks", mode="before")(_none_to_empty)

    def slots(self) -> list[tuple[str, BlockRef]]:
        """Every block with its slot path, in spec order: entry, filters, stop, exits."""
        return [
            ("entry", self.entry),
            *((f"filters.{i}", ref) for i, ref in enumerate(self.filters)),
            ("stop", self.stop),
            *((f"exits.{i}", ref) for i, ref in enumerate(self.exits)),
        ]

    def block_params(self, slot: str, registry: Mapping[str, BlockDefinition]) -> BlockParams:
        """The validated params (defaults applied) of the block in `slot`, e.g. 'exits.0'."""
        ref = dict(self.slots())[slot]
        return registry[ref.block].params.model_validate(ref.params)


@dataclass(frozen=True)
class SpecReport:
    spec: StrategySpec | None  # set only when the spec is valid
    errors: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    missing_blocks: tuple[str, ...] = ()
    unmet_data: tuple[str, ...] = ()  # data needs not available yet, e.g. rate_differential

    @property
    def ok(self) -> bool:
        return not self.errors


@dataclass(frozen=True)
class Strategy:
    """A valid spec with its blocks instantiated, ready for the engine."""

    spec: StrategySpec
    entry: EntryTrigger
    filters: tuple[Filter, ...]
    stop: StopRule
    exits: tuple[ExitRule, ...]

    @property
    def exit_names(self) -> tuple[str, ...]:
        return tuple(ref.block for ref in self.spec.exits)


def spec_hash(spec: StrategySpec) -> str:
    """A hash of the parsed spec's content: key order, comments and whitespace don't change it."""
    canonical = json.dumps(spec.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()[:16]


def validate_spec(
    raw: object,
    registry: Mapping[str, BlockDefinition],
    instruments: Mapping[str, Instrument] = INSTRUMENTS,
) -> SpecReport:
    """Check a parsed YAML spec. Collects every problem rather than stopping at the first."""
    if not isinstance(raw, dict):
        return SpecReport(
            spec=None, errors=(f"the spec must be a mapping of settings, got {type(raw).__name__}",)
        )
    try:
        spec = StrategySpec.model_validate(raw)
    except ValidationError as e:
        return SpecReport(
            spec=None, errors=tuple(_format_errors(e)), missing_blocks=_echo_missing(raw)
        )
    return check_spec(spec, registry, instruments)


def check_spec(
    spec: StrategySpec,
    registry: Mapping[str, BlockDefinition],
    instruments: Mapping[str, Instrument] = INSTRUMENTS,
) -> SpecReport:
    """Check an already-parsed spec against the registry and instruments."""
    check = _check(spec, registry, instruments)
    return SpecReport(
        spec=spec if not check.errors else None,
        errors=tuple(check.errors),
        warnings=tuple(check.warnings),
        missing_blocks=spec.missing_blocks,
        unmet_data=tuple(sorted(check.unmet_data)),
    )


def build_strategy(
    spec: StrategySpec,
    registry: Mapping[str, BlockDefinition],
    instruments: Mapping[str, Instrument] = INSTRUMENTS,
) -> Strategy:
    """Instantiate the spec's blocks. Raises InvalidSpec if the spec doesn't validate."""
    errors = _check(spec, registry, instruments).errors
    if errors:
        raise InvalidSpec("; ".join(errors))

    def build(slot: str) -> object:
        ref = dict(spec.slots())[slot]
        return registry[ref.block].build(spec.block_params(slot, registry))

    return Strategy(
        spec=spec,
        entry=cast(EntryTrigger, build("entry")),
        filters=tuple(cast(Filter, build(f"filters.{i}")) for i in range(len(spec.filters))),
        stop=cast(StopRule, build("stop")),
        exits=tuple(cast(ExitRule, build(f"exits.{i}")) for i in range(len(spec.exits))),
    )


# --- checks -----------------------------------------------------------------------------


@dataclass
class _Check:
    errors: list[str]
    warnings: list[str]
    unmet_data: set[str]


def _check(
    spec: StrategySpec,
    registry: Mapping[str, BlockDefinition],
    instruments: Mapping[str, Instrument],
) -> _Check:
    check = _Check(errors=_pair_errors(spec, instruments), warnings=[], unmet_data=set())
    definitions: dict[str, BlockDefinition] = {}
    params: dict[str, BlockParams] = {}
    for slot, ref in spec.slots():
        definition = _definition(slot, ref, registry, check.errors)
        if definition is None:
            continue
        definitions[slot] = definition
        if definition.intraday_only and spec.timeframe not in INTRADAY:
            check.errors.append(
                f"{slot}: {ref.block!r} works with times of day, so it needs an intraday"
                f" timeframe ({' or '.join(INTRADAY)}), not {spec.timeframe}"
            )
        try:
            params[slot] = definition.params.model_validate(ref.params)
        except ValidationError as e:
            check.errors.extend(_format_errors(e, prefix=f"{slot}.params"))
    for slot, definition in definitions.items():
        _check_requirements(slot, definition, definitions.get("entry"), check)
    check.errors.extend(_tunable_errors(spec, registry, params))
    return check


def _pair_errors(spec: StrategySpec, instruments: Mapping[str, Instrument]) -> list[str]:
    errors = []
    known = ", ".join(sorted(instruments))
    for i, pair in enumerate(spec.pairs):
        if pair not in instruments:
            errors.append(f"pairs: unknown pair {pair!r} (known: {known})")
        elif pair in spec.pairs[:i]:
            errors.append(f"pairs: {pair!r} is listed twice")
    return errors


def _definition(
    slot: str, ref: BlockRef, registry: Mapping[str, BlockDefinition], errors: list[str]
) -> BlockDefinition | None:
    definition = registry.get(ref.block)
    if definition is None:
        errors.append(f"{slot}: unknown block {ref.block!r}")
        return None
    expected = _SLOT_KIND[slot.split(".")[0]]
    if definition.kind != expected:
        errors.append(
            f"{slot}: {ref.block!r} is {_KIND_NOUN[definition.kind]}, not {_KIND_NOUN[expected]}"
        )
        return None
    return definition


def _check_requirements(
    slot: str, definition: BlockDefinition, entry: BlockDefinition | None, check: _Check
) -> None:
    """`entry` is None when the entry block is itself invalid (already reported)."""
    for need in sorted(definition.requires):
        if need in DATA_NOT_AVAILABLE_YET:
            check.unmet_data.add(need)
            check.warnings.append(
                f"{slot}: {definition.name!r} needs {need} data, which is not available"
                " yet (M4); backtests skip this strategy"
            )
        elif entry is not None and need not in entry.provides:
            check.errors.append(
                f"{slot}: {definition.name!r} needs {need},"
                f" which the entry {entry.name!r} does not provide"
            )


def _tunable_errors(
    spec: StrategySpec,
    registry: Mapping[str, BlockDefinition],
    params: Mapping[str, BlockParams],
) -> list[str]:
    count = len(spec.tunable)
    if not 1 <= count <= MAX_TUNABLES:
        return [f"tunable: needs 1 to {MAX_TUNABLES} settings, found {count}"]
    errors: list[str] = []
    slots = dict(spec.slots())
    for path, (low, high) in spec.tunable.items():
        match = _TUNABLE_PATH.match(path)
        if match is None:
            errors.append(
                f"tunable: {path!r} is not a param path (use entry.params.<name>,"
                " stop.params.<name>, filters.<i>.params.<name> or exits.<i>.params.<name>)"
            )
            continue
        slot = match["single"] or f"{match['list']}.{match['index']}"
        name = match["param"]
        if slot not in slots:
            errors.append(f"tunable: {path!r}: no {slot} in this spec")
            continue
        if slot not in params:
            continue  # the block itself is already reported as invalid
        ref, definition = slots[slot], registry[slots[slot].block]
        error = _tunable_error(path, name, (low, high), ref, definition, params[slot])
        if error:
            errors.append(f"tunable: {path!r}{error}")
    return errors


def _tunable_error(
    path: str,
    name: str,
    bounds: tuple[float, float],
    ref: BlockRef,
    definition: BlockDefinition,
    params: BlockParams,
) -> str | None:
    if name not in type(params).model_fields:
        return f": {definition.name} has no param {name!r}"
    value = getattr(params, name)
    if isinstance(value, bool) or not isinstance(value, int | float):
        return f" is not numeric (value {value!r})"
    low, high = bounds
    if not low < high:
        return f": low {low} must be below high {high}"
    for label, bound in (("low", low), ("high", high)):
        try:
            definition.params.model_validate({**ref.params, name: bound})
        except ValidationError as e:
            return f": {label} {bound} is not valid: {e.errors()[0]['msg']}"
    if not low <= value <= high:
        return f": value {value} is outside [{low}, {high}]"
    return None


def _format_errors(error: ValidationError, prefix: str = "") -> list[str]:
    out = []
    for item in error.errors():
        loc = ".".join(str(part) for part in item["loc"])
        where = ".".join(p for p in (prefix, loc) if p)
        out.append(f"{where}: {item['msg']}")
    return out


def _echo_missing(raw: Mapping[str, object]) -> tuple[str, ...]:
    missing = raw.get("missing_blocks")
    if isinstance(missing, list):
        return tuple(str(m) for m in missing)
    return ()
