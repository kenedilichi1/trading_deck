"""Validate strategy spec files and name the baseline each one must beat."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Final

from pydantic import ValidationError

from desk.market_data.domain.bar import Timeframe
from desk.strategies.application.ports import SpecFileError, SpecFiles
from desk.strategies.domain.blocks.base import BlockDefinition
from desk.strategies.domain.consistency import ConsistencyCheck
from desk.strategies.domain.spec import SpecReport, StrategySpec, validate_spec

NO_BASELINE: Final = "none on this timeframe"


@dataclass(frozen=True)
class FileReport:
    path: Path
    report: SpecReport
    # Per pair of the spec: the baselines with the same pair and timeframe (empty: none).
    baselines: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    # Bar-by-bar look-ahead and warm-up checks on stored bars (with_consistency_checks).
    checks: tuple[ConsistencyCheck, ...] = ()
    checked_on: str | None = None  # the bars they ran on, e.g. "EURUSD H4, 6000 bars"
    checked_at: datetime | None = None  # when they ran

    @property
    def ok(self) -> bool:
        return self.report.ok and not any(c.status == "fail" for c in self.checks)

    @property
    def errors(self) -> tuple[str, ...]:
        return self.report.errors + _check_errors(self.checks)

    @property
    def warnings(self) -> tuple[str, ...]:
        return self.report.warnings + _check_warnings(self.checks)

    @property
    def missing_blocks(self) -> tuple[str, ...]:
        return self.report.missing_blocks

    @property
    def unmet_data(self) -> tuple[str, ...]:
        return self.report.unmet_data

    def baseline_lines(self) -> list[str]:
        spec = self.report.spec
        if spec is None:
            return []
        return [
            f"{pair} {spec.timeframe}: {', '.join(names) or NO_BASELINE}"
            for pair, names in self.baselines.items()
        ]


def _check_errors(checks: Sequence[ConsistencyCheck]) -> tuple[str, ...]:
    return tuple(f"{c.name} check failed: {c.summary}" for c in checks if c.status == "fail")


def _check_warnings(checks: Sequence[ConsistencyCheck]) -> tuple[str, ...]:
    return tuple(f"{c.name} check: {c.summary}" for c in checks if c.status == "warn")


@dataclass(frozen=True)
class _Baseline:
    name: str
    pairs: tuple[str, ...]
    timeframe: Timeframe


def validate_files(
    paths: Sequence[Path],
    files: SpecFiles,
    registry: Mapping[str, BlockDefinition],
    baselines_dir: Path,
) -> list[FileReport]:
    """One report per spec file found under `paths` (folders expand to their *.yaml files)."""
    baselines = _baselines(files, baselines_dir)
    return [_validate_file(path, files, registry, baselines) for path in files.find(paths)]


def _validate_file(
    path: Path,
    files: SpecFiles,
    registry: Mapping[str, BlockDefinition],
    baselines: Sequence[_Baseline],
) -> FileReport:
    try:
        raw = files.load(path)
    except SpecFileError as e:
        return FileReport(path=path, report=SpecReport(spec=None, errors=(str(e),)))
    report = validate_spec(raw, registry)
    spec = report.spec
    if spec is None:
        return FileReport(path=path, report=report)
    matches = {pair: _matches(spec, pair, baselines) for pair in spec.pairs}
    return FileReport(path=path, report=report, baselines=matches)


def _matches(spec: StrategySpec, pair: str, baselines: Sequence[_Baseline]) -> tuple[str, ...]:
    return tuple(
        sorted(
            b.name
            for b in baselines
            if b.name != spec.name and b.timeframe is spec.timeframe and pair in b.pairs
        )
    )


def _baselines(files: SpecFiles, baselines_dir: Path) -> list[_Baseline]:
    """Pairs and timeframe of each readable baseline; the registry isn't needed for that."""
    out = []
    for path in files.find([baselines_dir]):
        try:
            spec = StrategySpec.model_validate(files.load(path))
        except (SpecFileError, ValidationError):
            continue  # reported when the baselines themselves are validated
        out.append(_Baseline(spec.name, spec.pairs, spec.timeframe))
    return out
