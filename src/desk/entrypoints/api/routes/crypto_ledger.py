"""/api/crypto/ledger and /api/crypto/scorecard: the trade ledger, its $20 reality view and the
per-strategy scorecards. Read-only analytics: nothing here places an order or changes a limit.

The ledger is derived on every read from its sources (the crypto journal, the spot paper state
and the exchange's position-close history), so a restart or a repeated read can never double-count
a trade. The close history is also merged into `runtime/gate_position_closes.jsonl`, because the
exchange only keeps a limited history."""

from collections.abc import Callable
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field

from desk.entrypoints.runners.crypto_ledger import CryptoLedgerService
from desk.entrypoints.runners.crypto_pauses import UNREADABLE, StrategyPauseService
from desk.market_data.infrastructure.gateio_public import GatePublicMarketData
from desk.operations.domain.crypto_autopilot import AutopilotDesk
from desk.operations.domain.reality_view import (
    CurveSkips,
    TradeReality,
    curve_model_text,
)
from desk.operations.domain.scorecard import StrategyScorecard, build_scorecards
from desk.operations.domain.strategy_pause import StrategyPauseEntry
from desk.operations.domain.trade_ledger import LedgerTrade, OpenTrade
from desk.risk.domain.crypto_policy import CryptoRiskPolicy
from desk.shared.domain.primitives import Side
from desk.trading.infrastructure.gateio_broker import GateBroker, GateCredentials


class TradeRealityView(BaseModel):
    capital_usdt: float
    placeable: bool
    reason: str | None
    qty: str | None
    effective_risk_pct: float | None
    fee_share_of_r: float | None
    fee_gate_passes: bool | None
    pnl_usdt: float | None
    r_multiple: float | None


class LedgerTradeView(BaseModel):
    trade_id: str
    desk: AutopilotDesk
    strategy: str
    symbol: str
    side: Literal["buy", "sell"]
    opened_at: datetime
    closed_at: datetime
    entry_price: str
    initial_stop: str
    exit_price: str | None
    exit_reason: str
    qty: str
    fees_usdt: str | None
    pnl_usdt: str | None
    r_multiple: float | None
    mfe_r: float | None
    mae_r: float | None
    regime: str | None
    research_gate_multiple: str | None
    source: str
    close_records: int
    warnings: list[str]
    reality: TradeRealityView


class OpenTradeView(BaseModel):
    desk: AutopilotDesk
    strategy: str
    symbol: str
    side: Literal["buy", "sell"]
    opened_at: datetime
    entry_price: str
    initial_stop: str
    qty: str


class LedgerResponse(BaseModel):
    count: int
    trades: list[LedgerTradeView]
    open_trades: list[OpenTradeView]
    unresolved: int
    warnings: list[str]


class CurvePointView(BaseModel):
    time: datetime
    equity_usdt: float


class CurveSkippedView(BaseModel):
    unplaceable: int
    fee_gate: int
    unpriced: int
    after_daily_stop: int
    after_weekly_stop: int
    after_drawdown_stop: int


class ScorecardRowView(BaseModel):
    """`research_*` fields and the other untagged statistics (fee share, excursions, unpriced and
    estimated counts) describe the research book: every priced trade at its actual R.
    `reality_trades`, `reality_expectancy_r`, `placeable_rate`, `psr`, `min_track_record_trades`,
    `trades_needed` and the curve are the promotion numbers: only trades placeable at the
    reference capital that also pass the micro-mode fee gate, at their reference-capital R."""

    desk: AutopilotDesk
    strategy: str
    research_trades: int
    unpriced_trades: int
    estimated_trades: int
    research_expectancy_r: float | None
    research_win_rate: float | None
    research_avg_win_r: float | None
    research_avg_loss_r: float | None
    research_profit_factor: float | None
    research_longest_losing_streak: int
    research_max_drawdown_r: float
    research_psr: float | None
    fee_share_of_r: float | None
    best_mfe_r: float | None
    worst_mae_r: float | None
    research_placeable_rate: float | None
    placeable_rate: float | None
    reality_trades: int
    reality_expectancy_r: float | None
    psr: float | None
    min_track_record_trades: int | None
    trades_needed: int | None
    research_gate_trades: int
    refused_at_capital_other: int
    curve_start_usdt: float
    curve: list[CurvePointView]
    curve_trades_taken: int
    curve_trades_skipped: int
    curve_skipped: CurveSkippedView
    curve_stopped_at: datetime | None
    paused: bool  # auto-paused: it manages its open position but opens nothing new
    pause_reason: str | None
    paused_at: datetime | None


class ScorecardResponse(BaseModel):
    capital_usdt: float
    promotion_fee_multiple: float  # the micro fee gate the promotion numbers are judged by
    curve_model: str
    unresolved: int
    unpriced_trades: int
    rows: list[ScorecardRowView]
    warnings: list[str] = Field(default_factory=list)


def _f(value: Decimal | None) -> float | None:
    return None if value is None else float(value)


def _side(side: Side) -> Literal["buy", "sell"]:
    return "buy" if side is Side.BUY else "sell"


def _trade_view(
    trade: LedgerTrade, reality: TradeReality, capital_usdt: Decimal
) -> LedgerTradeView:
    return LedgerTradeView(
        trade_id=trade.trade_id,
        desk=trade.desk,
        strategy=trade.strategy,
        symbol=trade.symbol,
        side=_side(trade.side),
        opened_at=trade.opened_at,
        closed_at=trade.closed_at,
        entry_price=str(trade.entry_price),
        initial_stop=str(trade.initial_stop),
        exit_price=None if trade.exit_price is None else str(trade.exit_price),
        exit_reason=trade.exit_reason,
        qty=str(trade.qty),
        fees_usdt=None if trade.fees_usdt is None else str(trade.fees_usdt),
        pnl_usdt=None if trade.pnl_usdt is None else str(trade.pnl_usdt),
        r_multiple=_f(trade.r_multiple),
        mfe_r=_f(trade.mfe_r),
        mae_r=_f(trade.mae_r),
        regime=trade.regime,
        research_gate_multiple=(
            None if trade.research_gate_multiple is None else f"{trade.research_gate_multiple:f}"
        ),
        source=trade.source,
        close_records=trade.close_records,
        warnings=list(trade.warnings),
        reality=TradeRealityView(
            capital_usdt=float(capital_usdt),
            placeable=reality.placeable,
            reason=reality.reason,
            qty=None if reality.qty is None else str(reality.qty),
            effective_risk_pct=_f(reality.effective_risk_pct),
            fee_share_of_r=_f(reality.fee_share_of_r),
            fee_gate_passes=reality.fee_gate_passes,
            pnl_usdt=_f(reality.pnl_usdt),
            r_multiple=_f(reality.r_multiple),
        ),
    )


def _open_view(trade: OpenTrade) -> OpenTradeView:
    return OpenTradeView(
        desk=trade.desk,
        strategy=trade.strategy,
        symbol=trade.symbol,
        side=_side(trade.side),
        opened_at=trade.opened_at,
        entry_price=str(trade.entry_price),
        initial_stop=str(trade.initial_stop),
        qty=str(trade.qty),
    )


def _skips_view(skips: CurveSkips) -> CurveSkippedView:
    return CurveSkippedView(**skips.model_dump())


def _scorecard_view(
    card: StrategyScorecard, states: dict[tuple[AutopilotDesk, str], StrategyPauseEntry] | None
) -> ScorecardRowView:
    research = card.research_stats
    promotion = card.promotion_stats
    reason: str | None
    paused_at: datetime | None
    if states is None:  # unreadable state: shown paused, as the run step treats it
        paused, reason, paused_at = True, UNREADABLE, None
    else:
        entry = states.get((card.desk, card.strategy))
        paused = entry is not None and entry.paused
        reason = entry.reason if entry is not None and paused else None
        paused_at = entry.paused_at if entry is not None and paused else None
    return ScorecardRowView(
        desk=card.desk,
        strategy=card.strategy,
        research_trades=card.research_trades,
        unpriced_trades=card.unpriced_trades,
        estimated_trades=card.estimated_trades,
        research_expectancy_r=research.expectancy_r,
        research_win_rate=research.win_rate,
        research_avg_win_r=research.avg_win_r,
        research_avg_loss_r=research.avg_loss_r,
        research_profit_factor=research.profit_factor,
        research_longest_losing_streak=research.longest_losing_streak,
        research_max_drawdown_r=research.max_drawdown_r,
        research_psr=research.psr,
        fee_share_of_r=card.fee_share_of_r,
        best_mfe_r=card.best_mfe_r,
        worst_mae_r=card.worst_mae_r,
        research_placeable_rate=card.research_placeable_rate,
        placeable_rate=card.placeable_rate,
        reality_trades=card.reality_trades,
        reality_expectancy_r=card.reality_expectancy_r,
        psr=promotion.psr,
        min_track_record_trades=promotion.min_trl,
        trades_needed=card.trades_needed,
        research_gate_trades=card.research_gate_trades,
        refused_at_capital_other=card.refused_at_capital_other,
        curve_start_usdt=float(card.curve.start_equity_usdt),
        curve=[
            CurvePointView(time=p.time, equity_usdt=float(p.equity_usdt)) for p in card.curve.points
        ],
        curve_trades_taken=card.curve.trades_taken,
        curve_trades_skipped=card.curve.trades_skipped,
        curve_skipped=_skips_view(card.curve.skips),
        curve_stopped_at=card.curve.stopped_at,
        paused=paused,
        pause_reason=reason,
        paused_at=paused_at,
    )


def crypto_ledger_router(
    *,
    crypto_journal_path: Path,
    runtime_dir: Path,
    audit_path: Path,
    clock: Callable[[], datetime],
    crypto_policy_loader: Callable[[], CryptoRiskPolicy],
    gateio_factory: Callable[[], GatePublicMarketData],
    gateio_preflight_factory: Callable[[GateCredentials], GateBroker] | None,
    env_path: Path,
    service: CryptoLedgerService | None = None,
    pauses: StrategyPauseService | None = None,
) -> APIRouter:
    router = APIRouter()
    service = service or CryptoLedgerService(
        crypto_journal_path=crypto_journal_path,
        runtime_dir=runtime_dir,
        audit_path=audit_path,
        clock=clock,
        crypto_policy_loader=crypto_policy_loader,
        gateio_factory=gateio_factory,
        gateio_preflight_factory=gateio_preflight_factory,
        env_path=env_path,
    )

    def unique(warnings: list[str]) -> list[str]:
        return list(dict.fromkeys(warnings))

    @router.get("/api/crypto/ledger")
    def get_crypto_ledger(
        desk: AutopilotDesk | None = None,
        strategy: str | None = None,
        limit: int = Query(default=200, ge=1, le=1000),
    ) -> LedgerResponse:
        """Round-trip trades of both desks, newest first, each re-priced on the reference
        capital (the $20 reality view). Open positions are listed apart, not as trades."""
        warnings: list[str] = []
        policy = service.policy(warnings)
        rules = service.rules(policy)
        build = service.load(policy, warnings)

        def keep(d: AutopilotDesk, strat: str) -> bool:
            return (desk is None or d == desk) and (strategy is None or strat == strategy)

        trades = sorted(
            (t for t in build.trades if keep(t.desk, t.strategy)),
            key=lambda t: (t.closed_at, t.symbol, t.side.value, t.opened_at),
            reverse=True,
        )
        shown = service.price(trades[:limit], policy, rules, warnings)
        return LedgerResponse(
            count=len(trades),
            trades=[_trade_view(t, r, rules.capital_usdt) for t, r in shown],
            open_trades=[_open_view(o) for o in build.open_trades if keep(o.desk, o.strategy)],
            unresolved=build.unresolved,
            warnings=unique(warnings),
        )

    @router.get("/api/crypto/scorecard")
    def get_crypto_scorecard(desk: AutopilotDesk | None = None) -> ScorecardResponse:
        """One row per (desk, strategy): the statistics in R, the fee share, the share of
        trades placeable on the reference capital, and the curve of that small account."""
        warnings: list[str] = []
        policy = service.policy(warnings)
        rules = service.rules(policy)
        build = service.load(policy, warnings)
        trades = [t for t in build.trades if desk is None or t.desk == desk]
        cards = build_scorecards(service.price(trades, policy, rules, warnings), rules)
        states = pauses.persisted() if pauses is not None else {}
        if states is None:
            warnings.append(f"Strategy pause state: {UNREADABLE}.")
        return ScorecardResponse(
            capital_usdt=float(rules.capital_usdt),
            promotion_fee_multiple=float(rules.min_fee_multiple),
            curve_model=curve_model_text(rules),
            unresolved=build.unresolved if desk in (None, "testnet") else 0,
            unpriced_trades=sum(c.unpriced_trades for c in cards),
            rows=[_scorecard_view(c, states) for c in cards],
            warnings=unique(warnings),
        )

    return router
