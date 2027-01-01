"""How a spec file and its validation report look to the dashboard, shared by the strategies
routes and the strategy-validate job."""

from datetime import datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from desk.strategies.application.validate_inbox import FileReport


class ConsistencyCheckView(BaseModel):
    """One look-ahead or warm-up check: pass, warn, fail (fails validation) or skipped."""

    name: Literal["lookahead", "warmup"]
    status: Literal["pass", "warn", "fail", "skipped"]
    summary: str
    details: list[str]


class SpecFileView(BaseModel):
    """The validation of one spec file."""

    path: str
    ok: bool
    name: str | None
    version: int | None
    pairs: list[str]
    timeframe: str | None
    errors: list[str]
    warnings: list[str]
    missing_blocks: list[str]
    unmet_data: list[str]
    baselines_to_beat: dict[str, list[str]]  # per pair: the baselines on the same timeframe
    checks: list[ConsistencyCheckView] = []  # only when validated against stored bars
    checked_on: str | None = None  # the bars the checks ran on
    checked_at: datetime | None = None  # when they ran
    # The shown checks were run on a spec that has since changed (only on the strategies list).
    checks_stale: bool = False


def spec_file_view(report: FileReport, root: Path) -> SpecFileView:
    spec = report.report.spec
    return SpecFileView(
        path=display_path(report.path, root),
        ok=report.ok,
        name=spec.name if spec else report.path.stem,
        version=spec.version if spec else None,
        pairs=list(spec.pairs) if spec else [],
        timeframe=str(spec.timeframe) if spec else None,
        errors=list(report.errors),
        warnings=list(report.warnings),
        missing_blocks=list(report.missing_blocks),
        unmet_data=list(report.unmet_data),
        baselines_to_beat={pair: list(names) for pair, names in report.baselines.items()},
        checks=[
            ConsistencyCheckView(
                name=c.name, status=c.status, summary=c.summary, details=list(c.details)
            )
            for c in report.checks
        ],
        checked_on=report.checked_on,
        checked_at=report.checked_at,
    )


def display_path(path: Path, strategies_root: Path) -> str:
    """`strategies/inbox/x.yaml`: relative to the folder that holds strategies/."""
    try:
        return str(path.resolve().relative_to(strategies_root.resolve().parent))
    except ValueError:
        return str(path)
