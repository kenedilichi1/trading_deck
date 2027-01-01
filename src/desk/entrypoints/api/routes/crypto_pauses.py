"""/api/crypto/strategies: the auto-pause state of every strategy, and the owner's resume.

Auto-pause is reduce-only (a paused strategy keeps managing its open position and opens nothing
new). Pausing happens in the run step; the only way back is the owner's resume here."""

import json
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator

from desk.entrypoints.runners.crypto_pauses import (
    PauseStatus,
    StrategyNotPaused,
    StrategyPauseService,
)
from desk.operations.domain.crypto_autopilot import AutopilotDesk
from desk.operations.infrastructure.strategy_pause_store import StrategyPauseStoreError
from desk.risk.domain.crypto_policy import CryptoAutoPause, CryptoRiskPolicy
from desk.risk.infrastructure.crypto_policy_file import CryptoRiskPolicyError


class StrategyPauseRow(BaseModel):
    desk: AutopilotDesk
    strategy: str
    paused: bool
    paused_at: datetime | None
    reason: str | None
    resumed_at: datetime | None
    resume_reason: str | None
    since: datetime | None  # only trades closed after this count (the last resume)
    evaluated: bool  # False: the ledger could not be read in full, so the numbers are missing
    trades_since_resume: int | None
    cumulative_r: float | None
    drawdown_r: float | None  # now, from the peak
    max_drawdown_r: float | None  # the deepest fall since the baseline (what the rule reads)
    expectancy_r: float | None


class StrategyPausesResponse(BaseModel):
    max_drawdown_r: float
    min_trades_for_expectancy: int
    rows: list[StrategyPauseRow]
    warnings: list[str] = Field(default_factory=list)


class ResumeStrategyRequest(BaseModel):
    """Resuming is deliberate: the word RESUME typed exactly, and why."""

    confirm: Literal["RESUME"]
    reason: str = Field(max_length=500)

    @field_validator("reason")
    @classmethod
    def _reason_given(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("say why the strategy is being resumed")
        return value.strip()


class ResumedStrategy(BaseModel):
    desk: AutopilotDesk
    strategy: str
    paused: bool
    resumed_at: datetime | None
    resume_reason: str | None


def _f(value: object) -> float | None:
    return None if value is None else float(value)  # type: ignore[arg-type]


def _row(status: PauseStatus) -> StrategyPauseRow:
    return StrategyPauseRow(
        desk=status.desk,
        strategy=status.strategy,
        paused=status.paused,
        paused_at=status.paused_at,
        reason=status.reason,
        resumed_at=status.resumed_at,
        resume_reason=status.resume_reason,
        since=status.since,
        evaluated=status.evaluated,
        trades_since_resume=status.trades_since_resume,
        cumulative_r=_f(status.cumulative_r),
        drawdown_r=_f(status.drawdown_r),
        max_drawdown_r=_f(status.max_drawdown_r),
        expectancy_r=_f(status.expectancy_r),
    )


def crypto_pauses_router(
    *,
    pauses: StrategyPauseService,
    crypto_policy_loader: Callable[[], CryptoRiskPolicy],
    write: Callable[..., None],
    audit_path: Path,
    clock: Callable[[], datetime],
) -> APIRouter:
    router = APIRouter()

    @router.get("/api/crypto/strategies/pauses")
    def get_strategy_pauses() -> StrategyPausesResponse:
        """Every strategy's auto-pause state, its drawdown and expectancy in R since its last
        resume, and the thresholds. Read-only: it never pauses or resumes anything."""
        warnings: list[str] = []
        policy: CryptoRiskPolicy | None
        try:
            policy = crypto_policy_loader()
        except CryptoRiskPolicyError as exc:
            policy = None
            warnings.append(f"The crypto risk policy could not be read ({exc}); using defaults.")
        rule = policy.auto_pause if policy is not None else CryptoAutoPause()
        rows, more = pauses.report(policy)
        return StrategyPausesResponse(
            max_drawdown_r=float(rule.max_drawdown_r),
            min_trades_for_expectancy=rule.min_trades_for_expectancy,
            rows=[_row(r) for r in rows],
            warnings=list(dict.fromkeys([*warnings, *more])),
        )

    @router.post("/api/crypto/strategies/{desk}/{strategy}/resume", dependencies=[Depends(write)])
    def resume_strategy(
        desk: AutopilotDesk, strategy: str, body: ResumeStrategyRequest
    ) -> ResumedStrategy:
        """Resume a paused strategy (the owner's typed RESUME and a reason). OWNER ONLY: agents
        must never call this. The strategy's rule then counts only trades that close after
        now. Not paused: 409."""
        try:
            entry = pauses.resume(desk, strategy, body.reason)
        except StrategyNotPaused as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except StrategyPauseStoreError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        audit_path.parent.mkdir(parents=True, exist_ok=True)
        with audit_path.open("a", encoding="utf-8") as handle:
            handle.write(
                json.dumps(
                    {
                        "time": clock().isoformat(),
                        "event": "strategy_resumed",
                        "desk": desk,
                        "strategy": strategy,
                        "reason": body.reason,
                    }
                )
                + "\n"
            )
        return ResumedStrategy(
            desk=desk,
            strategy=strategy,
            paused=entry.paused,
            resumed_at=entry.resumed_at,
            resume_reason=entry.resume_reason,
        )

    return router
