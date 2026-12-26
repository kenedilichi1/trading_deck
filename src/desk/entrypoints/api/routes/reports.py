"""Read-only backtest report routes: list saved reports and inspect one in detail."""

import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from desk.research.domain.result import Metrics

_SAFE_ID = re.compile(r"^[A-Za-z0-9._-]+$")


class ReportSummary(BaseModel):
    id: str
    strategy: str
    version: int | None
    source: str | None
    pair: str
    timeframe: str
    generated_at: datetime
    first_bar: str | None
    last_bar: str | None
    bars: int
    metrics: Metrics
    verdict: str | None
    beats_baseline: bool | None


class EquityPoint(BaseModel):
    trade_date: str | None
    time: str
    equity: float


class ReportDetail(ReportSummary):
    baseline_comparison: dict[str, Any] | None
    trades: list[dict[str, Any]]
    skipped: dict[str, int]
    limit_warning: str | None
    limit_breaches: list[dict[str, Any]]
    missing_trade_days_count: int
    data_source: str | None
    equity_daily: list[EquityPoint]


def _as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _as_list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _parse_stamp(stem: str, fallback: Path) -> datetime:
    stamp = stem.rsplit("-", 1)[-1]
    try:
        return datetime.strptime(stamp, "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
    except ValueError:
        return datetime.fromtimestamp(fallback.stat().st_mtime, tz=UTC)


def _summary_from(path: Path, data: dict[str, Any]) -> ReportSummary:
    strategy = _as_dict(data.get("strategy"))
    period = _as_dict(data.get("period"))
    raw_comparison = data.get("baseline_comparison")
    comparison = raw_comparison if isinstance(raw_comparison, dict) else None
    beats = comparison.get("beats") if comparison else None
    verdict_raw = comparison.get("verdict") if comparison else None
    return ReportSummary(
        id=path.stem,
        strategy=str(strategy.get("name", path.stem)),
        version=strategy.get("version") if isinstance(strategy.get("version"), int) else None,
        source=str(strategy["source"]) if strategy.get("source") is not None else None,
        pair=str(data["pair"]),
        timeframe=str(data["timeframe"]),
        generated_at=_parse_stamp(path.stem, path),
        first_bar=str(period["first_bar"]) if period.get("first_bar") is not None else None,
        last_bar=str(period["last_bar"]) if period.get("last_bar") is not None else None,
        bars=int(period.get("bars", 0)),
        metrics=Metrics.model_validate(data["metrics"]),
        verdict=str(verdict_raw) if verdict_raw else None,
        beats_baseline=beats if isinstance(beats, bool) else None,
    )


def _detail_from(path: Path, data: dict[str, Any]) -> ReportDetail:
    summary = _summary_from(path, data)
    points = [EquityPoint.model_validate(p) for p in _as_list(data.get("equity_daily"))]
    skipped = {str(k): int(v) for k, v in _as_dict(data.get("skipped")).items()}
    raw_comparison = data.get("baseline_comparison")
    comparison = raw_comparison if isinstance(raw_comparison, dict) else None
    return ReportDetail(
        **summary.model_dump(),
        baseline_comparison=comparison,
        trades=[t for t in _as_list(data.get("trades")) if isinstance(t, dict)],
        skipped=skipped,
        limit_warning=str(data["limit_warning"]) if data.get("limit_warning") else None,
        limit_breaches=[b for b in _as_list(data.get("limit_breaches")) if isinstance(b, dict)],
        missing_trade_days_count=len(_as_list(data.get("missing_trade_days"))),
        data_source=str(data["data_source"]) if data.get("data_source") else None,
        equity_daily=points,
    )


def reports_router(reports_dir: Path) -> APIRouter:
    router = APIRouter(prefix="/api/reports")

    @router.get("")
    def list_reports() -> list[ReportSummary]:
        if not reports_dir.is_dir():
            return []
        found: list[ReportSummary] = []
        for path in reports_dir.glob("*.json"):
            if not path.is_file() or path.is_symlink():
                continue
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                if not isinstance(data, dict):
                    continue
                found.append(_summary_from(path, data))
            except (OSError, ValueError, KeyError, TypeError):
                continue
        found.sort(key=lambda r: (r.generated_at, r.id), reverse=True)
        return found

    @router.get("/{report_id}")
    def get_report(report_id: str) -> ReportDetail:
        if not _SAFE_ID.match(report_id) or ".." in report_id:
            raise HTTPException(status_code=404, detail="no such report")
        root = reports_dir.resolve()
        candidate = (reports_dir / f"{report_id}.json").resolve()
        if not candidate.is_relative_to(root) or not candidate.is_file():
            raise HTTPException(status_code=404, detail="no such report")
        try:
            data = json.loads(candidate.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise HTTPException(status_code=404, detail="no such report")
            return _detail_from(candidate, data)
        except (OSError, ValueError, KeyError, TypeError) as e:
            raise HTTPException(status_code=404, detail="report could not be read") from e

    return router
