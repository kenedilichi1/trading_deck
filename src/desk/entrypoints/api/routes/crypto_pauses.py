"""/api/crypto/strategies: the auto-pause state of every strategy, and the owner's resume.

Auto-pause is reduce-only (a paused strategy keeps managing its open position and opens nothing
new). Pausing happens in the run step; the only way back is the owner's resume here."""

from collections.abc import Callable
from datetime import datetime
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator

from desk.entrypoints.runners.crypto_pauses import (
    PauseStatus,
    ResumeNotAudited,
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
    resumable: bool  # True only for a normally paused row with readable pause records
    assumed_loss_trades: int | None  # trades in the numbers counted as -1R for lack of a price
    # A data hold is not an owner pause: no new entries because the trade history could not be
    # read for too long. It lifts by itself, so `resumable` is false for it.
    data_hold: bool
    unjudged_since: datetime | None
    failed_checks: int


class StrategyPausesResponse(BaseModel):
    max_drawdown_r: float
    min_trades_for_expectancy: int
    unevaluated: int  # active strategies whose trade history could not be judged
    data_holds: int  # of those, the ones on a data hold
    attention: str | None  # plain words for the owner when `unevaluated` is above zero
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


def _f(value: Decimal | None) -> float | None:
    return None if value is None else float(value)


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
        resumable=status.resumable,
        assumed_loss_trades=status.assumed_loss_trades,
        data_hold=status.data_hold,
        unjudged_since=status.unjudged_since,
        failed_checks=status.failed_checks,
    )


def crypto_pauses_router(
    *,
    pauses: StrategyPauseService,
    crypto_policy_loader: Callable[[], CryptoRiskPolicy],
    write: Callable[..., None],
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
        report = pauses.report(policy)
        return StrategyPausesResponse(
            max_drawdown_r=float(rule.max_drawdown_r),
            min_trades_for_expectancy=rule.min_trades_for_expectancy,
            unevaluated=report.unevaluated,
            data_holds=report.data_holds,
            attention=report.attention,
            rows=[_row(r) for r in report.rows],
            warnings=list(dict.fromkeys([*warnings, *report.warnings])),
        )

    @router.post("/api/crypto/strategies/{desk}/{strategy}/resume", dependencies=[Depends(write)])
    def resume_strategy(
        desk: AutopilotDesk, strategy: str, body: ResumeStrategyRequest
    ) -> ResumedStrategy:
        """Resume a paused strategy (the owner's typed RESUME and a reason). OWNER ONLY: agents
        must never call this. The strategy's rule then counts only trades that close after
        now. Not paused: 409. The audit row is written first: if that fails, or the pause
        records cannot be read, nothing is resumed (503)."""
        try:
            entry = pauses.resume(desk, strategy, body.reason)
        except StrategyNotPaused as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except (StrategyPauseStoreError, ResumeNotAudited) as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        return ResumedStrategy(
            desk=desk,
            strategy=strategy,
            paused=entry.paused,
            resumed_at=entry.resumed_at,
            resume_reason=entry.resume_reason,
        )

    return router
