"""Load, price and cache the trade ledger for the dashboard's ledger and scorecard pages.

Read-only analytics: nothing here places an order or changes a limit. The ledger is derived on
every read from its sources (the crypto journal, the spot paper state and the exchange's
position-close history), so a restart or a repeated read can never double-count a trade. The
close history is merged into `runtime/gate_position_closes.jsonl` because the exchange only
keeps a limited history. Warnings are appended to a list the caller shows to the owner."""

import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Final

from desk.entrypoints.runners.gate_testnet import gate_testnet_broker_from_env
from desk.market_data.domain.instrument import CRYPTO_INSTRUMENTS
from desk.market_data.infrastructure.gateio_public import GatePublicMarketData
from desk.operations.application.research_gate_marks import mark_research_gate
from desk.operations.application.testnet_ledger import build_testnet_trades
from desk.operations.domain.crypto_autopilot import AutopilotDesk
from desk.operations.domain.reality_view import (
    RealityRules,
    TradeReality,
    VenueMinimums,
    reprice_trade,
    unplaceable_reality,
)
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
from desk.trading.infrastructure.gateio_broker import GateBroker, GateBrokerError, GateCredentials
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
_FLATTEN_EVENT: Final = "crypto_positions_flattened"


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


def flatten_times(audit_path: Path) -> tuple[datetime, ...]:
    """When the dashboard's emergency flatten ran, from the audit log (bad lines are skipped)."""
    if not audit_path.is_file():
        return ()
    times: list[datetime] = []
    for line in audit_path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            entry = json.loads(line)
            if isinstance(entry, dict) and entry.get("event") == _FLATTEN_EVENT:
                at = datetime.fromisoformat(str(entry["time"]))
                times.append(at if at.tzinfo is not None else at.replace(tzinfo=UTC))
        except (ValueError, KeyError):
            continue
    return tuple(times)


@dataclass(frozen=True)
class _CachedCloses:
    fetched_at: datetime
    closes: tuple[PositionClose, ...]
    warnings: tuple[str, ...]


@dataclass(frozen=True)
class _CachedMinimums:
    expires_at: datetime
    minimums: VenueMinimums
    warning: str | None  # kept with a fallback so every request that uses it shows it


class CryptoLedgerService:
    def __init__(
        self,
        *,
        crypto_journal_path: Path,
        runtime_dir: Path,
        audit_path: Path,
        clock: Callable[[], datetime],
        crypto_policy_loader: Callable[[], CryptoRiskPolicy],
        gateio_factory: Callable[[], GatePublicMarketData],
        gateio_preflight_factory: Callable[[GateCredentials], GateBroker] | None,
        env_path: Path,
    ) -> None:
        self._journal = JsonlCryptoDecisionJournal(crypto_journal_path)
        self._close_store = JsonlPositionCloseStore(runtime_dir / "gate_position_closes.jsonl")
        self._spot_state_path = runtime_dir / "spot_paper_state.json"
        self._audit_path = audit_path
        self._clock = clock
        self._policy_loader = crypto_policy_loader
        self._gateio_factory = gateio_factory
        self._broker_factory = gateio_preflight_factory
        self._env_path = env_path
        self._close_cache: _CachedCloses | None = None
        self._minimums_cache: dict[str, _CachedMinimums] = {}

    def policy(self, warnings: list[str]) -> CryptoRiskPolicy | None:
        try:
            return self._policy_loader()
        except CryptoRiskPolicyError as exc:
            warnings.append(f"The crypto risk policy could not be read ({exc}); using defaults.")
            return None

    @staticmethod
    def rules(policy: CryptoRiskPolicy | None) -> RealityRules:
        micro = policy.micro_mode if policy is not None else CryptoMicroMode()
        view = policy.reality_view if policy is not None else CryptoRealityView()
        return RealityRules(
            capital_usdt=view.capital_usdt,
            base_risk_pct=micro.base_risk_pct,
            max_risk_pct=micro.max_risk_pct,
            min_fee_multiple=micro.min_fee_multiple,
            min_reward_risk=micro.min_reward_risk,
            max_drawdown_pct=micro.max_drawdown_pct,
            daily_loss_pct=micro.daily_loss_pct,
            weekly_loss_pct=micro.weekly_loss_pct,
        )

    def fee_rate(
        self, symbol: str, policy: CryptoRiskPolicy | None, warnings: list[str]
    ) -> Decimal:
        """One side's taker fee for `symbol`: the rate the fee gate and the ledger use."""
        found = self._minimums(symbol, policy, warnings)
        return found.fee_rate if found is not None else _PERP_FEE_RATE

    def load(self, policy: CryptoRiskPolicy | None, warnings: list[str]) -> LedgerBuild:
        testnet, _ = self._testnet_build(policy, warnings)
        spot_trades, spot_opens, _ = self._spot_ledger(warnings)
        return LedgerBuild(
            trades=mark_research_gate((*testnet.trades, *spot_trades), self._journal.read_all()),
            open_trades=(*testnet.open_trades, *spot_opens),
            unresolved=testnet.unresolved,
            warnings=testnet.warnings,
        )

    def closed_trades(
        self,
        desk: AutopilotDesk,
        policy: CryptoRiskPolicy | None,
        warnings: list[str],
        *,
        fresh: bool = False,
    ) -> tuple[LedgerTrade, ...] | None:
        """One desk's closed trades, or None when they cannot be built completely (an exchange
        history that could not be fetched, an unreadable spot state). Auto-pause judges only
        complete data: a partial ledger must neither pause nor un-pause a strategy. `fresh`
        skips the close-history cache (the run step's check must see this step's closes);
        dashboard reads keep the cache."""
        if desk == "spot_paper":
            spot_trades, _, ok = self._spot_ledger(warnings)
            return tuple(spot_trades) if ok else None
        built, complete = self._testnet_build(policy, warnings, fresh=fresh)
        return built.trades if complete else None

    def _testnet_build(
        self, policy: CryptoRiskPolicy | None, warnings: list[str], *, fresh: bool = False
    ) -> tuple[LedgerBuild, bool]:
        """The testnet trades from the journal and the exchange closes, and whether the
        exchange history was read in full. The build's warnings are added to `warnings`."""

        def fee_rate(symbol: str) -> Decimal:
            return self.fee_rate(symbol, policy, warnings)

        closes, complete = self._exchange_closes(policy, warnings, fresh=fresh)
        built = build_testnet_trades(
            self._journal.read_all(),
            closes,
            fee_rate_for=fee_rate,
            flatten_times=flatten_times(self._audit_path),
        )
        warnings.extend(built.warnings)
        return built, complete

    def price(
        self,
        trades: Sequence[LedgerTrade],
        policy: CryptoRiskPolicy | None,
        rules: RealityRules,
        warnings: list[str],
    ) -> list[tuple[LedgerTrade, TradeReality]]:
        priced: list[tuple[LedgerTrade, TradeReality]] = []
        for trade in trades:
            found = self._minimums(trade.symbol, policy, warnings)
            reality = (
                unplaceable_reality(f"no exchange order minimums known for {trade.symbol}")
                if found is None
                else reprice_trade(trade, found, rules)
            )
            priced.append((trade, reality))
        return priced

    def _exchange_closes(
        self, policy: CryptoRiskPolicy | None, warnings: list[str], *, fresh: bool = False
    ) -> tuple[tuple[PositionClose, ...], bool]:
        """Closes from the exchange (merged into the store), or what the store already holds,
        and whether the exchange history was read in full (False: the stored closes may lack
        recent ones). Only read in testnet mode."""
        now = self._clock()
        cached = self._close_cache
        if not fresh and cached is not None and now - cached.fetched_at < _CLOSE_CACHE_TTL:
            warnings.extend(cached.warnings)
            return cached.closes, True
        stored = self._close_store.read_all()
        if policy is None or policy.account_mode != "testnet":
            warnings.append(
                "Exchange close history was not fetched: it is only read in testnet mode."
            )
            return stored, False
        conn = gate_testnet_broker_from_env(self._env_path, self._broker_factory)
        if conn.broker is None:
            if conn.warning is not None:
                warnings.append(conn.warning)
            return stored, False
        try:
            fetch = conn.broker.fetch_position_close_history()
            merged = self._close_store.merge(fetch.closes)
        except (GateBrokerError, OSError) as exc:
            warnings.append(
                "Exchange close history could not be fetched; using stored closes and the "
                f"journal only ({conn.scrub(str(exc))})."
            )
            return stored, False
        self._close_cache = _CachedCloses(now, merged, fetch.warnings)
        warnings.extend(fetch.warnings)
        return merged, True

    def _spot_ledger(self, warnings: list[str]) -> tuple[list[LedgerTrade], list[OpenTrade], bool]:
        """Spot paper trades and open positions, and whether the state was read (a missing
        file is a complete, empty answer; an unreadable one is not)."""
        if not self._spot_state_path.exists():
            return [], [], True
        try:
            # Read-only: a snapshot that saved a new peak could race the runner's own save.
            snap = SpotPaperBroker(self._spot_state_path).read_snapshot()
        except SpotPaperError as exc:
            warnings.append(f"Spot paper state could not be read: {exc}")
            return [], [], False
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
        return [spot_trade_to_ledger(t) for t in snap.closed_trades], opens, True

    def _minimums(
        self, symbol: str, policy: CryptoRiskPolicy | None, warnings: list[str]
    ) -> VenueMinimums | None:
        """The exchange's order minimums for `symbol`, cached; a fallback is cached with its
        warning. None when the symbol is not a known crypto instrument."""
        now = self._clock()
        cached = self._minimums_cache.get(symbol)
        if cached is not None and now < cached.expires_at:
            if cached.warning is not None:
                warnings.append(cached.warning)
            return cached.minimums
        inst = CRYPTO_INSTRUMENTS.get(symbol)
        if inst is None or inst.min_qty is None or inst.qty_step is None:
            warnings.append(f"{symbol}: not a known crypto instrument with order minimums.")
            return None
        spot = inst.market_kind == "crypto_spot"
        max_leverage = Decimal(1) if spot or policy is None else policy.leverage.max_leverage
        try:
            client = self._gateio_factory()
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
                    fee_rate=(
                        spec.taker_fee_rate if spec.taker_fee_rate is not None else _PERP_FEE_RATE
                    ),
                    max_leverage=max_leverage,
                )
            self._minimums_cache[symbol] = _CachedMinimums(now + _MINIMUMS_TTL, found, None)
            return found
        except Exception as exc:  # the public API can fail in many ways; the ledger still loads
            warning = (
                f"{symbol}: exchange order minimums unavailable ({exc}); using default minimums."
            )
            fallback = VenueMinimums(
                min_qty=inst.min_qty,
                qty_step=inst.qty_step,
                min_notional_usdt=_SPOT_FALLBACK_MIN_QUOTE if spot else Decimal(0),
                fee_rate=_SPOT_FALLBACK_FEE_RATE if spot else _PERP_FEE_RATE,
                max_leverage=max_leverage,
            )
            self._minimums_cache[symbol] = _CachedMinimums(now + _FALLBACK_TTL, fallback, warning)
            warnings.append(warning)
            return fallback
