"""GET /api/strategies: the baselines and the inbox, validated, with the latest backtest of each."""

import json
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel

from desk.entrypoints.api.jobs import SpecFileView
from desk.entrypoints.runners.research import validate_specs
from desk.research.domain.result import Metrics
from desk.strategies.application.validate_inbox import FileReport
from desk.strategies.domain.blocks.base import BlockDefinition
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
    )


def display_path(path: Path, strategies_root: Path) -> str:
    """`strategies/inbox/x.yaml`: relative to the folder that holds strategies/."""
    try:
        return str(path.resolve().relative_to(strategies_root.resolve().parent))
    except ValueError:
        return str(path)


def strategies_router(
    registry_factory: Callable[[], Mapping[str, BlockDefinition]],
    strategies_root: Path,
    reports_dir: Path,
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
            view = spec_file_view(report, strategies_root)
            group: Literal["baseline", "inbox"] = (
                "baseline" if report.path.parent.name == "baselines" else "inbox"
            )
            entries.append(
                StrategyEntry(
                    **view.model_dump(),
                    group=group,
                    status="ok" if view.ok else "invalid",
                    latest_backtest=latest.get(view.name or ""),
                )
            )
        entries.sort(key=lambda e: (e.group != "baseline", e.name or ""))
        return StrategiesView(strategies=entries)

    return router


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
