"""Add the look-ahead and warm-up checks to a spec's validation report, on stored bars."""

import logging
from collections.abc import Callable, Mapping
from dataclasses import replace
from datetime import datetime

import pandas as pd

from desk.market_data.domain.instrument import INSTRUMENTS, Instrument
from desk.strategies.application.ports import BarReader
from desk.strategies.application.validate_inbox import FileReport
from desk.strategies.domain.blocks.base import BlockDefinition
from desk.strategies.domain.consistency import (
    MAX_BARS,
    ConsistencyCheck,
    run_consistency_checks,
)
from desk.strategies.domain.session import StrategySession
from desk.strategies.domain.spec import StrategySpec, build_strategy

_LOG = logging.getLogger(__name__)

NO_BARS_HINT = (
    "No stored bars for this pair and timeframe: open Market data → Update to fetch them."
)


def with_consistency_checks(
    report: FileReport,
    store: BarReader,
    registry: Mapping[str, BlockDefinition],
    instruments: Mapping[str, Instrument] = INSTRUMENTS,
    *,
    now: datetime | None = None,
    checkpoint: Callable[[], None] | None = None,
) -> FileReport:
    """`report` plus the consistency checks run on the stored bars of the spec's first pair
    that has any. A spec that is not valid, or that needs data the validation does not load,
    is not run (the checks are reported as skipped); skipped checks never fail the file."""
    spec = report.report.spec
    if spec is None or not report.report.ok:
        return report
    if report.unmet_data:
        needs = ", ".join(report.unmet_data)
        return replace(
            report,
            checks=_skipped(f"Needs {needs} data, which validation does not load: not tested."),
        )
    unreadable: list[str] = []
    for pair in spec.pairs:
        try:
            bars = store.read(pair, spec.timeframe)
        except Exception as e:  # one bad file must not stop the rest of the validation
            _LOG.warning("stored %s %s bars could not be read: %s", pair, spec.timeframe, e)
            unreadable.append(f"{pair} {spec.timeframe}")
            continue
        if not bars.empty:
            return _run(report, pair, bars, registry, instruments, now, checkpoint)
    if unreadable:
        hint = (
            f"Could not read the stored bars for {', '.join(unreadable)}:"
            " open Market data to check your files."
        )
        return replace(report, checks=_skipped(hint))
    return replace(report, checks=_skipped(NO_BARS_HINT))


def consistency_on_bars(
    spec: StrategySpec,
    pair: str,
    bars: pd.DataFrame,
    registry: Mapping[str, BlockDefinition],
    instruments: Mapping[str, Instrument] = INSTRUMENTS,
    checkpoint: Callable[[], None] | None = None,
) -> tuple[tuple[ConsistencyCheck, ...], str | None]:
    """The checks for `spec` on `bars` of `pair`, and a description of the bars used. A
    strategy that crashes on the bars gives skipped checks that say so."""
    used = bars.iloc[-MAX_BARS:]
    index = pd.DatetimeIndex(used.index)
    on = f"{pair} {spec.timeframe}, {len(used)} bars ({index[0]:%Y-%m-%d} to {index[-1]:%Y-%m-%d})"
    raised: list[BaseException] = []

    def guarded() -> None:
        if checkpoint is not None:
            try:
                checkpoint()
            except BaseException as e:  # a cancel must get through the crash guard below
                raised.append(e)
                raise

    try:
        strategy = build_strategy(spec, registry, instruments)
        session = StrategySession(strategy, instruments[pair], spec.timeframe, registry=registry)
        return run_consistency_checks(session, used, checkpoint=guarded), on
    except Exception as e:  # a strategy that crashes on real bars must not crash the report
        if raised:
            raise
        _LOG.warning("consistency checks of %s could not run: %s", spec.name, e)
        return _skipped(f"Could not run on {on}: {type(e).__name__}: {e}"), None


def _run(
    report: FileReport,
    pair: str,
    bars: pd.DataFrame,
    registry: Mapping[str, BlockDefinition],
    instruments: Mapping[str, Instrument],
    now: datetime | None,
    checkpoint: Callable[[], None] | None,
) -> FileReport:
    spec = report.report.spec
    assert spec is not None
    checks, on = consistency_on_bars(spec, pair, bars, registry, instruments, checkpoint)
    return replace(report, checks=checks, checked_on=on, checked_at=now if on else None)


def _skipped(why: str) -> tuple[ConsistencyCheck, ...]:
    return (
        ConsistencyCheck("lookahead", "skipped", why),
        ConsistencyCheck("warmup", "skipped", why),
    )
