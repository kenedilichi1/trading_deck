"""/api/crypto/ledger and /api/crypto/scorecard: the trade ledger, its $20 reality view and the
per-strategy scorecards. Read-only analytics: nothing here places an order or changes a limit.

The ledger is derived on every read from its sources (the crypto journal, the spot paper state
and the exchange's position-close history), so a restart or a repeated read can never double-count
a trade. The close history is also merged into `runtime/gate_position_closes.jsonl`, because the
exchange only keeps a limited history."""

from collections.abc import Callable, Sequence
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Final, Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field

from desk.entrypoints.runners.env import read_dotenv, scrub_credentials
from desk.market_data.domain.instrument import CRYPTO_INSTRUMENTS
from desk.market_data.infrastructure.gateio_public import GatePublicMarketData
from desk.operations.application.testnet_ledger import build_testnet_trades
from desk.operations.domain.crypto_autopilot import AutopilotDesk
from desk.operations.domain.reality_view import (
    RealityRules,
    TradeReality,
    VenueMinimums,
    reprice_trade,
)
from desk.operations.domain.scorecard import StrategyScorecard, build_scorecards
from desk.operations.domain.trade_ledger import (
    LedgerBuild,
    LedgerTrade,
    OpenTrade,
    classify_exit_reason,
)
from desk.operations.infrastructure.crypto_journal import JsonlCryptoDecisionJournal
from desk.operations.infrastructure.position_close_store import JsonlPositionCloseStore
from desk.risk.domain.crypto_policy import CryptoMicroMode, CryptoRealityView, CryptoRiskPolicy
from desk.risk.infrastructure.crypto_policy_file import CryptoRiskPolicyError
from desk.shared.domain.primitives import Side
from desk.trading.domain.position_close import PositionClose
from desk.trading.infrastructure.gateio_broker import (
    GateBroker,
    GateBrokerError,
    GateCredentials,
)
from desk.trading.infrastructure.spot_paper_broker import (
    SpotPaperBroker,
    SpotPaperClosedTrade,
    SpotPaperError,
)

_CLOSE_CACHE_TTL: Final = timedelta(seconds=60)
_MINIMUMS_TTL: Final = timedelta(hours=1)
_FALLBACK_TTL: Final = timedelta(minutes=5)
_PERP_FEE_RATE: Final = Decimal("0.00055")  # the executor's default taker fee per side
_SPOT_FALLBACK_FEE_RATE: Final = Decimal("0.002")
_SPOT_FALLBACK_MIN_QUOTE: Final = Decimal("3")
_GENERIC_MINIMUMS: Final = VenueMinimums(
    min_qty=Decimal(1), qty_step=Decimal(1), fee_rate=_PERP_FEE_RATE
)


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
    source: str
    close_records: int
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


class ScorecardRowView(BaseModel):
    desk: AutopilotDesk
    strategy: str
    trades: int
    unpriced_trades: int
    expectancy_r: float | None
    win_rate: float | None
    avg_win_r: float | None
    avg_loss_r: float | None
    profit_factor: float | None
    longest_losing_streak: int
    max_drawdown_r: float
    fee_share_of_r: float | None
    best_mfe_r: float | None
    worst_mae_r: float | None
    placeable_rate: float | None
    reality_trades: int
    reality_expectancy_r: float | None
    psr: float | None
    min_track_record_trades: int | None
    trades_needed: int | None
    curve_start_usdt: float
    curve: list[CurvePointView]
    curve_trades_taken: int
    curve_trades_skipped: int
    curve_stopped_at: datetime | None


class ScorecardResponse(BaseModel):
    capital_usdt: float
    rows: list[ScorecardRowView]
    warnings: list[str] = Field(default_factory=list)


def spot_trade_to_ledger(trade: SpotPaperClosedTrade) -> LedgerTrade:
    """Map a closed spot paper trade (long-only) onto a ledger record."""
    return LedgerTrade(
        trade_id=trade.position_id,
        desk="spot_paper",
        strategy=trade.strategy,
        symbol=trade.symbol,
        side=Side.BUY,
        opened_at=trade.opened_at,
        closed_at=trade.closed_at,
        entry_price=trade.entry_price,
        initial_stop=trade.stop_loss,
        exit_price=trade.exit_price,
        exit_reason=classify_exit_reason(trade.exit_reason),
        qty=trade.qty,
        take_profit=trade.take_profit,
        fees_usdt=trade.fees_usdt,
        pnl_usdt=trade.net_pnl_usdt,
        r_multiple=trade.r_multiple,
        mfe_r=trade.mfe_r,
        mae_r=trade.mae_r,
        source="spot_paper",
    )


def _f(value: Decimal | None) -> float | None:
    return None if value is None else float(value)


def _side(side: Side) -> Literal["buy", "sell"]:
    return "buy" if side is Side.BUY else "sell"


def _trade_view(trade: LedgerTrade, reality: TradeReality, rules: RealityRules) -> LedgerTradeView:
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
        source=trade.source,
        close_records=trade.close_records,
        reality=TradeRealityView(
            capital_usdt=float(rules.capital_usdt),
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


def _scorecard_view(card: StrategyScorecard) -> ScorecardRowView:
    stats = card.stats
    return ScorecardRowView(
        desk=card.desk,
        strategy=card.strategy,
        trades=card.trades,
        unpriced_trades=card.unpriced_trades,
        expectancy_r=stats.expectancy_r,
        win_rate=stats.win_rate,
        avg_win_r=stats.avg_win_r,
        avg_loss_r=stats.avg_loss_r,
        profit_factor=stats.profit_factor,
        longest_losing_streak=stats.longest_losing_streak,
        max_drawdown_r=stats.max_drawdown_r,
        fee_share_of_r=card.fee_share_of_r,
        best_mfe_r=card.best_mfe_r,
        worst_mae_r=card.worst_mae_r,
        placeable_rate=card.placeable_rate,
        reality_trades=card.reality_trades,
        reality_expectancy_r=card.reality_expectancy_r,
        psr=stats.psr,
        min_track_record_trades=stats.min_trl,
        trades_needed=card.trades_needed,
        curve_start_usdt=float(card.curve.start_equity_usdt),
        curve=[
            CurvePointView(time=p.time, equity_usdt=float(p.equity_usdt)) for p in card.curve.points
        ],
        curve_trades_taken=card.curve.trades_taken,
        curve_trades_skipped=card.curve.trades_skipped,
        curve_stopped_at=card.curve.stopped_at,
    )


def crypto_ledger_router(
    *,
    crypto_journal_path: Path,
    runtime_dir: Path,
    clock: Callable[[], datetime],
    crypto_policy_loader: Callable[[], CryptoRiskPolicy],
    gateio_factory: Callable[[], GatePublicMarketData],
    gateio_preflight_factory: Callable[[GateCredentials], GateBroker] | None,
    env_path: Path,
) -> APIRouter:
    router = APIRouter()
    journal = JsonlCryptoDecisionJournal(crypto_journal_path)
    close_store = JsonlPositionCloseStore(runtime_dir / "gate_position_closes.jsonl")
    spot_state_path = runtime_dir / "spot_paper_state.json"
    close_cache: dict[str, tuple[datetime, tuple[PositionClose, ...]]] = {}
    minimums_cache: dict[str, tuple[datetime, VenueMinimums]] = {}

    def policy_or_none(warnings: list[str]) -> CryptoRiskPolicy | None:
        try:
            return crypto_policy_loader()
        except CryptoRiskPolicyError as exc:
            warnings.append(f"The crypto risk policy could not be read ({exc}); using defaults.")
            return None

    def exchange_closes(
        policy: CryptoRiskPolicy | None, warnings: list[str]
    ) -> tuple[PositionClose, ...]:
        """Closes from the exchange (merged into the store), or what the store already holds."""
        now = clock()
        cached = close_cache.get("closes")
        if cached is not None and now - cached[0] < _CLOSE_CACHE_TTL:
            return cached[1]
        stored = close_store.read_all()
        if policy is None or policy.account_mode == "live":
            warnings.append("Exchange close history was not fetched (not in testnet mode).")
            return stored
        env = read_dotenv(env_path)
        api_key = env.get("GATE_TESTNET_API_KEY", "").strip()
        api_secret = env.get("GATE_TESTNET_API_SECRET", "").strip()
        if not api_key or not api_secret:
            warnings.append(
                "Exchange close history was not fetched: no Gate.io testnet credentials in .env."
            )
            return stored
        creds = GateCredentials(api_key=api_key, api_secret=api_secret)
        broker = (
            gateio_preflight_factory(creds)
            if gateio_preflight_factory is not None
            else GateBroker(account_mode="testnet", credentials=creds, timeout=10.0)
        )
        if broker.account_mode == "live":
            warnings.append("Exchange close history was not fetched (broker is in live mode).")
            return stored
        try:
            merged = close_store.merge(broker.position_close_history())
        except (GateBrokerError, OSError) as exc:
            warnings.append(
                "Exchange close history could not be fetched; using stored closes and the "
                f"journal only ({scrub_credentials(str(exc), api_secret, api_key)})."
            )
            return stored
        close_cache["closes"] = (now, merged)
        return merged

    def spot_ledger(warnings: list[str]) -> tuple[list[LedgerTrade], list[OpenTrade]]:
        if not spot_state_path.exists():
            return [], []
        try:
            snap = SpotPaperBroker(spot_state_path).snapshot()
        except SpotPaperError as exc:
            warnings.append(f"Spot paper state could not be read: {exc}")
            return [], []
        opens = [
            OpenTrade(
                desk="spot_paper",
                strategy=pos.strategy,
                symbol=pos.symbol,
                side=Side.BUY,
                opened_at=pos.opened_at,
                entry_price=pos.entry_price,
                initial_stop=pos.stop_loss,
                qty=pos.qty,
            )
            for pos in snap.positions
        ]
        return [spot_trade_to_ledger(t) for t in snap.closed_trades], opens

    def load(policy: CryptoRiskPolicy | None, warnings: list[str]) -> LedgerBuild:
        testnet = build_testnet_trades(journal.read_all(), exchange_closes(policy, warnings))
        spot_trades, spot_opens = spot_ledger(warnings)
        return LedgerBuild(
            trades=(*testnet.trades, *spot_trades),
            open_trades=(*testnet.open_trades, *spot_opens),
            unresolved=testnet.unresolved,
        )

    def reality_rules(policy: CryptoRiskPolicy | None) -> RealityRules:
        micro = policy.micro_mode if policy is not None else CryptoMicroMode()
        view = policy.reality_view if policy is not None else CryptoRealityView()
        return RealityRules(
            capital_usdt=view.capital_usdt,
            base_risk_pct=micro.base_risk_pct,
            max_risk_pct=micro.max_risk_pct,
            min_fee_multiple=micro.min_fee_multiple,
            min_reward_risk=micro.min_reward_risk,
            max_drawdown_pct=micro.max_drawdown_pct,
        )

    def minimums_for(
        symbol: str, policy: CryptoRiskPolicy | None, warnings: list[str]
    ) -> VenueMinimums:
        now = clock()
        cached = minimums_cache.get(symbol)
        if cached is not None and now < cached[0]:
            return cached[1]
        inst = CRYPTO_INSTRUMENTS.get(symbol)
        if inst is None or inst.min_qty is None or inst.qty_step is None:
            return _GENERIC_MINIMUMS
        spot = inst.market_kind == "crypto_spot"
        try:
            client = gateio_factory()
            if spot:
                rules = client.fetch_spot_pair_rules(symbol)
                found = VenueMinimums(
                    min_qty=rules.min_base_amount,
                    qty_step=Decimal(1).scaleb(-rules.amount_precision),
                    min_notional_usdt=rules.min_quote_amount,
                    fee_rate=rules.fee_rate,
                )
            else:
                spec = client.fetch_futures_contract_spec(symbol)
                found = VenueMinimums(
                    min_qty=spec.min_qty,
                    qty_step=spec.quanto_multiplier,
                    fee_rate=_PERP_FEE_RATE,
                    max_leverage=(
                        policy.leverage.max_leverage if policy is not None else Decimal(1)
                    ),
                )
            minimums_cache[symbol] = (now + _MINIMUMS_TTL, found)
            return found
        except Exception as exc:
            warnings.append(
                f"{symbol}: exchange order minimums unavailable ({exc}); using default minimums."
            )
            fallback = VenueMinimums(
                min_qty=inst.min_qty,
                qty_step=inst.qty_step,
                min_notional_usdt=_SPOT_FALLBACK_MIN_QUOTE if spot else Decimal(0),
                fee_rate=_SPOT_FALLBACK_FEE_RATE if spot else _PERP_FEE_RATE,
                max_leverage=(
                    Decimal(1) if spot or policy is None else policy.leverage.max_leverage
                ),
            )
            minimums_cache[symbol] = (now + _FALLBACK_TTL, fallback)
            return fallback

    def priced(
        trades: Sequence[LedgerTrade],
        policy: CryptoRiskPolicy | None,
        rules: RealityRules,
        warnings: list[str],
    ) -> list[tuple[LedgerTrade, TradeReality]]:
        return [
            (t, reprice_trade(t, minimums_for(t.symbol, policy, warnings), rules)) for t in trades
        ]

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
        policy = policy_or_none(warnings)
        rules = reality_rules(policy)
        build = load(policy, warnings)

        def keep(d: AutopilotDesk, strat: str) -> bool:
            return (desk is None or d == desk) and (strategy is None or strat == strategy)

        trades = sorted(
            (t for t in build.trades if keep(t.desk, t.strategy)),
            key=lambda t: t.closed_at,
            reverse=True,
        )
        shown = priced(trades[:limit], policy, rules, warnings)
        return LedgerResponse(
            count=len(trades),
            trades=[_trade_view(t, r, rules) for t, r in shown],
            open_trades=[_open_view(o) for o in build.open_trades if keep(o.desk, o.strategy)],
            unresolved=build.unresolved,
            warnings=unique(warnings),
        )

    @router.get("/api/crypto/scorecard")
    def get_crypto_scorecard(desk: AutopilotDesk | None = None) -> ScorecardResponse:
        """One row per (desk, strategy): the statistics in R, the fee share, the share of
        trades placeable on the reference capital, and the curve of that small account."""
        warnings: list[str] = []
        policy = policy_or_none(warnings)
        rules = reality_rules(policy)
        build = load(policy, warnings)
        trades = [t for t in build.trades if desk is None or t.desk == desk]
        cards = build_scorecards(priced(trades, policy, rules, warnings), rules)
        return ScorecardResponse(
            capital_usdt=float(rules.capital_usdt),
            rows=[_scorecard_view(c) for c in cards],
            warnings=unique(warnings),
        )

    return router
