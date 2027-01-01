"""GET /api/strategies: the baselines and the inbox, validated, with the latest backtest of each."""

import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter
from pydantic import BaseModel

from desk.entrypoints.api.spec_views import (
    ConsistencyCheckView,
    SpecFileView,
    display_path,
    spec_file_view,
)
from desk.entrypoints.runners.research import validate_specs
from desk.research.domain.result import Metrics
from desk.strategies.application.ports import CheckResults, StoredChecks
from desk.strategies.application.validate_inbox import FileReport
from desk.strategies.domain.blocks.base import BlockDefinition
from desk.strategies.domain.spec import spec_hash
from desk.strategies.infrastructure.spec_file import YamlSpecFiles


class LatestBacktest(BaseModel):
    pair: str
    generated_at: datetime
    metrics: Metrics
    verdict: str | None  # against the best baseline
    report_markdown: str
    report_json: str


class StrategyEntry(SpecFileView):
    group: Literal["baseline", "inbox"]
    status: Literal["ok", "invalid"]
    latest_backtest: LatestBacktest | None


class StrategiesView(BaseModel):
    strategies: list[StrategyEntry]


def strategies_router(
    registry_factory: Callable[[], Mapping[str, BlockDefinition]],
    strategies_root: Path,
    reports_dir: Path,
    check_results: CheckResults | None = None,
) -> APIRouter:
    router = APIRouter()

    @router.get("/api/strategies")
    def get_strategies() -> StrategiesView:
        reports = validate_specs(
            [],
            registry=registry_factory(),
            strategies_root=strategies_root,
            files=_FilesInside(strategies_root),
        )
        latest = latest_backtests(reports_dir)
        entries = []
        for report in reports:
            report, stale = _with_stored_checks(report, strategies_root, check_results)
            view = spec_file_view(report, strategies_root)
            if stale is not None:
                view = view.model_copy(update=_stale_fields(stale))
            group: Literal["baseline", "inbox"] = (
                "baseline" if report.path.parent.name == "baselines" else "inbox"
            )
            entries.append(
                StrategyEntry(
                    **view.model_dump(exclude={"checks_stale"}),
                    group=group,
                    status="ok" if view.ok else "invalid",
                    checks_stale=stale is not None,
                    latest_backtest=latest.get(view.name or ""),
                )
            )
        entries.sort(key=lambda e: (e.group != "baseline", e.name or ""))
        return StrategiesView(strategies=entries)

    return router


def _stale_fields(stored: StoredChecks) -> dict[str, Any]:
    return {
        "checks": [
            ConsistencyCheckView(
                name=c.name, status=c.status, summary=c.summary, details=list(c.details)
            )
            for c in stored.checks
        ],
        "checked_on": stored.checked_on,
        "checked_at": stored.checked_at,
    }


def _with_stored_checks(
    report: FileReport, strategies_root: Path, results: CheckResults | None
) -> tuple[FileReport, StoredChecks | None]:
    """`report` with the last stored check results of its file, and the results themselves
    when they are stale. Nothing is run here. Results stored for an older version of the
    spec are not counted against the file; the caller shows them marked stale."""
    spec = report.report.spec
    if results is None or spec is None:
        return report, None
    stored = results.load(display_path(report.path, strategies_root))
    if stored is None:
        return report, None
    if stored.spec_hash != spec_hash(spec):
        return report, stored
    return (
        replace(
            report, checks=stored.checks, checked_on=stored.checked_on, checked_at=stored.checked_at
        ),
        None,
    )


class _FilesInside:
    """The SpecFiles port, limited to files whose real location is inside strategies/: a
    symlink pointing out of it is not a strategy."""

    def __init__(self, root: Path) -> None:
        self._root = root.resolve()
        self._files = YamlSpecFiles()

    def find(self, paths: Sequence[Path]) -> list[Path]:
        return [p for p in self._files.find(paths) if p.resolve().is_relative_to(self._root)]

    def load(self, path: Path) -> object:
        return self._files.load(path)


def latest_backtests(reports_dir: Path) -> dict[str, LatestBacktest]:
    """The newest report of each strategy (by the timestamp in the file name)."""
    newest: dict[str, tuple[str, LatestBacktest]] = {}
    if not reports_dir.is_dir():
        return {}
    for path in reports_dir.glob("*.json"):
        stamp = path.stem.rsplit("-", 1)[-1]
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            name = data["strategy"]["name"]
            generated = datetime.strptime(stamp, "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
            comparison = data.get("baseline_comparison")
            report = LatestBacktest(
                pair=data["pair"],
                generated_at=generated,
                metrics=Metrics.model_validate(data["metrics"]),
                verdict=comparison["verdict"] if comparison else None,
                report_markdown=str(path.with_suffix(".md")),
                report_json=str(path),
            )
        except (OSError, ValueError, KeyError, TypeError):
            continue  # not a report of ours
        if name not in newest or stamp > newest[name][0]:
            newest[name] = (stamp, report)
    return {name: report for name, (_, report) in newest.items()}
