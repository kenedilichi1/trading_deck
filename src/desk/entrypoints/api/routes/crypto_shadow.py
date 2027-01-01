"""/api/crypto/shadow and /api/crypto/shadow/summary: the signals the desk did not take, scored
as if they had been (triple barrier, in R net of costs). Read-only analytics: nothing here places
an order, proposes a trade or changes a limit.

Derived on every read from the crypto journal and the bars, so a restart or a repeated read can
never double-count a signal. Resolved scores are cached in `runtime/crypto_shadow_cache.jsonl`."""

from collections.abc import Callable
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field

from desk.entrypoints.runners.crypto_ledger import CryptoLedgerService
from desk.entrypoints.runners.crypto_shadow import CryptoShadowService
from desk.market_data.infrastructure.gateio_public import GatePublicMarketData
from desk.operations.domain.crypto_autopilot import AutopilotDesk
from desk.operations.domain.shadow_ledger import (
    ReasonShadowRow,
    ScoredShadow,
    StrategyShadowRow,
    reason_label,
    summarize_shadow,
)
from desk.risk.domain.crypto_policy import CryptoRiskPolicy
from desk.shared.domain.primitives import Side
from desk.trading.infrastructure.gateio_broker import GateBroker, GateCredentials


class ShadowSignalView(BaseModel):
    signal_id: str
    desk: AutopilotDesk
    strategy: str
    symbol: str
    side: Literal["buy", "sell"]
    bar_time: datetime
    journaled_at: datetime
    reason: str
    reason_label: str
    reason_text: str
    entry_price: str
    stop_loss: str
    take_profit: str | None
    status: Literal["resolved", "pending"]
    exit_reason: Literal["stop", "target", "time"] | None
    exit_time: datetime | None
    exit_price: str | None
    gross_r: float | None
    cost_r: float | None
    net_r: float | None
    bars_seen: int


class ShadowResponse(BaseModel):
    count: int
    signals: list[ShadowSignalView]
    warnings: list[str] = Field(default_factory=list)


class ShadowStrategyRowView(BaseModel):
    desk: AutopilotDesk
    strategy: str
    signals: int
    resolved: int
    pending: int
    expectancy_net_r: float | None
    win_rate: float | None
    safety_stop_signals: int


class ShadowReasonRowView(BaseModel):
    reason: str
    label: str
    blocked: int
    resolved: int
    pending: int
    avg_net_r: float | None
    blocked_winners: int | None
    blocked_losers: int | None
    text: str


class ShadowSummaryResponse(BaseModel):
    strategies: list[ShadowStrategyRowView]
    reasons: list[ShadowReasonRowView]
    warnings: list[str] = Field(default_factory=list)


def _f(value: Decimal | None) -> float | None:
    return None if value is None else float(value)


def _signal_view(item: ScoredShadow) -> ShadowSignalView:
    s, o = item.signal, item.outcome
    return ShadowSignalView(
        signal_id=s.signal_id,
        desk=s.desk,
        strategy=s.strategy,
        symbol=s.symbol,
        side="buy" if s.side is Side.BUY else "sell",
        bar_time=s.bar_time,
        journaled_at=s.journaled_at,
        reason=s.reason,
        reason_label=reason_label(s.reason),
        reason_text=s.reason_text,
        entry_price=str(s.entry_price),
        stop_loss=str(s.stop_loss),
        take_profit=None if s.take_profit is None else str(s.take_profit),
        status=o.status,
        exit_reason=o.exit_reason,
        exit_time=o.exit_time,
        exit_price=None if o.exit_price is None else str(o.exit_price),
        gross_r=_f(o.gross_r),
        cost_r=_f(o.cost_r),
        net_r=_f(o.net_r),
        bars_seen=o.bars_seen,
    )


def _strategy_view(row: StrategyShadowRow) -> ShadowStrategyRowView:
    return ShadowStrategyRowView(
        desk=row.desk,
        strategy=row.strategy,
        signals=row.signals,
        resolved=row.resolved,
        pending=row.pending,
        expectancy_net_r=_f(row.expectancy_net_r),
        win_rate=_f(row.win_rate),
        safety_stop_signals=row.safety_stop_signals,
    )


def _reason_view(row: ReasonShadowRow) -> ShadowReasonRowView:
    return ShadowReasonRowView(
        reason=row.reason,
        label=row.label,
        blocked=row.blocked,
        resolved=row.resolved,
        pending=row.pending,
        avg_net_r=_f(row.avg_net_r),
        blocked_winners=row.blocked_winners,
        blocked_losers=row.blocked_losers,
        text=row.text,
    )


def crypto_shadow_router(
    *,
    crypto_journal_path: Path,
    runtime_dir: Path,
    strategies_root: Path,
    data_root: Path,
    audit_path: Path,
    clock: Callable[[], datetime],
    crypto_policy_loader: Callable[[], CryptoRiskPolicy],
    gateio_factory: Callable[[], GatePublicMarketData],
    gateio_preflight_factory: Callable[[GateCredentials], GateBroker] | None,
    env_path: Path,
) -> APIRouter:
    router = APIRouter()
    ledger = CryptoLedgerService(
        crypto_journal_path=crypto_journal_path,
        runtime_dir=runtime_dir,
        audit_path=audit_path,
        clock=clock,
        crypto_policy_loader=crypto_policy_loader,
        gateio_factory=gateio_factory,
        gateio_preflight_factory=gateio_preflight_factory,
        env_path=env_path,
    )
    service = CryptoShadowService(
        crypto_journal_path=crypto_journal_path,
        runtime_dir=runtime_dir,
        strategies_root=strategies_root,
        data_root=data_root,
        clock=clock,
        gateio_factory=gateio_factory,
        ledger=ledger,
    )

    def load(desk: AutopilotDesk | None) -> tuple[list[ScoredShadow], list[str]]:
        warnings: list[str] = []
        policy = ledger.policy(warnings)
        items = [
            s for s in service.scored(policy, warnings) if desk is None or s.signal.desk == desk
        ]
        return items, list(dict.fromkeys(warnings))

    @router.get("/api/crypto/shadow")
    def get_crypto_shadow(
        desk: AutopilotDesk | None = None,
        strategy: str | None = None,
        reason: str | None = None,
        limit: int = Query(default=200, ge=1, le=1000),
    ) -> ShadowResponse:
        """Signals that were not taken, newest first, each with its triple-barrier outcome in R
        net of costs (pending until enough bars exist)."""
        items, warnings = load(desk)
        kept = sorted(
            (
                i
                for i in items
                if (strategy is None or i.signal.strategy == strategy)
                and (reason is None or i.signal.reason == reason)
            ),
            key=lambda i: (i.signal.bar_time, i.signal.signal_id),
            reverse=True,
        )
        return ShadowResponse(
            count=len(kept),
            signals=[_signal_view(i) for i in kept[:limit]],
            warnings=warnings,
        )

    @router.get("/api/crypto/shadow/summary")
    def get_crypto_shadow_summary(desk: AutopilotDesk | None = None) -> ShadowSummaryResponse:
        """Per strategy: untaken signals, resolved and pending, expectancy and win rate. Per
        reason (the attribution): how many signals it blocked, what they would have earned and
        whether the blocker saved or cost money."""
        items, warnings = load(desk)
        summary = summarize_shadow(items)
        return ShadowSummaryResponse(
            strategies=[_strategy_view(r) for r in summary.strategies],
            reasons=[_reason_view(r) for r in summary.reasons],
            warnings=warnings,
        )

    return router
