"""Crypto dashboard HTTP routes:
`GET /api/crypto/status`, `GET /api/crypto/funding`, `GET /api/crypto/bars`,
`GET /api/crypto/stream`, `GET /api/crypto/journal`, `POST /api/crypto/fetch`,
`POST /api/crypto/backtest`, `POST /api/crypto/funding-capture`,
`POST /api/crypto/preflight`, and split kill switches
(`/api/crypto/kill-switch[/clear]`, `/api/kill-switch/global[/clear]`).
"""

import asyncio
import json
import math
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Final, Literal

import pandas as pd
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, field_validator

from desk.entrypoints.api.jobs.manager import JobManager
from desk.entrypoints.api.jobs.models import (
    CryptoBacktestJob,
    CryptoBacktestParams,
    CryptoFetchJob,
    CryptoFetchParams,
    CryptoFundingCaptureJob,
    CryptoFundingCaptureParams,
    CryptoRunStepJob,
    CryptoRunStepParams,
    CryptoValidateJob,
    CryptoValidateParams,
    Job,
)
from desk.entrypoints.api.spec_views import display_path
from desk.entrypoints.runners.env import read_dotenv, scrub_credentials
from desk.market_data.domain.bar import Timeframe
from desk.market_data.domain.instrument import CRYPTO_INSTRUMENTS, MarketKind
from desk.market_data.infrastructure.funding_store import ParquetFundingStore
from desk.market_data.infrastructure.gateio_public import (
    CryptoTick,
    GateCategory,
    GateMarketDataError,
    GatePublicMarketData,
)
from desk.market_data.infrastructure.gateio_ws import stream_gate_ws_ticks
from desk.market_data.infrastructure.parquet_store import ParquetBarStore
from desk.market_data.infrastructure.read_models import BarView
from desk.operations.infrastructure.crypto_journal import JsonlCryptoDecisionJournal
from desk.risk.domain.crypto_policy import CryptoRiskPolicy
from desk.risk.infrastructure.crypto_policy_file import (
    CryptoRiskPolicyError,
    load_crypto_risk_policy,
)
from desk.risk.infrastructure.kill_switch import flag_engaged, write_flag
from desk.risk.infrastructure.read_models import KillSwitchState, kill_switch_state
from desk.shared.domain.time import iso_utc
from desk.shared.infrastructure.paths import REPO_ROOT
from desk.strategies.application.ports import SpecFileError
from desk.strategies.domain.blocks.base import BlockDefinition
from desk.strategies.domain.spec import validate_spec
from desk.strategies.infrastructure.spec_file import load_spec_file
from desk.trading.infrastructure.gateio_broker import (
    CryptoOpenPosition,
    GateBroker,
    GateBrokerError,
    GateCredentials,
    GatePermissionError,
)

_DEFAULT_REASON: Final = "engaged from the dashboard"

CryptoTickStreamFactory = Callable[
    [str, GateCategory, Callable[[], Awaitable[bool]]],
    AsyncIterator[CryptoTick | GateMarketDataError],
]


def _default_crypto_stream(
    symbol: str,
    category: GateCategory,
    is_disconnected: Callable[[], Awaitable[bool]],
) -> AsyncIterator[CryptoTick | GateMarketDataError]:
    return stream_gate_ws_ticks(
        symbol,
        category=category,
        is_disconnected=is_disconnected,
    )


class CryptoInstrumentView(BaseModel):
    symbol: str
    base: str
    quote: str
    market_kind: MarketKind
    min_qty: str
    qty_step: str
    funding_interval_hours: int | None
    latest_funding_rate_pct: float | None
    latest_annualized_pct: float | None
    latest_funding_time: datetime | None
    funding_count: int


class CryptoStrategyView(BaseModel):
    ok: bool
    errors: list[str]
    name: str
    pairs: list[str]
    timeframe: str | None
    direction: str | None
    tunable_count: int
    source: str
    path: str


class CryptoPolicySummary(BaseModel):
    account_mode: Literal["paper", "testnet", "live"]
    allowed_pairs: list[str]
    risk_pct: float
    max_risk_pct: float
    default_leverage: float
    max_leverage: float
    daily_loss_pct: float
    weekly_loss_pct: float
    max_drawdown_pct: float
    max_open_positions: int
    max_group_risk_pct: float


class CryptoStatusResponse(BaseModel):
    mode: Literal["paper", "testnet", "live"] = "paper"
    policy: CryptoPolicySummary | None = None
    policy_error: str | None = None
    kill_switch: KillSwitchState
    forex_kill_switch: KillSwitchState
    global_kill_switch: KillSwitchState
    effective_killed: bool
    instruments: list[CryptoInstrumentView]
    strategies: list[CryptoStrategyView]


class CryptoPreflightCheck(BaseModel):
    name: str
    ok: bool
    detail: str


class CryptoPreflightResponse(BaseModel):
    ok: bool
    configured: bool
    account_mode: str
    has_contract_trade: bool = False
    has_spot_trade: bool = False
    has_withdrawal_permission: bool = False
    checks: list[CryptoPreflightCheck]
    error: str | None = None


class CryptoFundingItem(BaseModel):
    funding_time: datetime
    rate: str
    rate_pct: float
    annualized_pct: float


class CryptoFundingResponse(BaseModel):
    symbol: str
    count: int
    latest_rate_pct: float | None
    latest_annualized_pct: float | None
    avg_annualized_pct: float | None
    items: list[CryptoFundingItem]


class CryptoBarsResponse(BaseModel):
    symbol: str
    timeframe: str
    digits: int
    source: Literal["live", "stored"] = "stored"
    warning: str | None = None
    count: int
    bars: list[BarView]


class CryptoJournalItem(BaseModel):
    time: datetime
    strategy: str
    symbol: str
    side: str
    client_order_id: str
    outcome: Literal["filled", "dry_run", "rejected", "emergency_closed"]
    qty: str
    entry_price: str
    stop_loss: str
    bull_case: str
    bear_case: str
    reasons: list[str]
    kill_switch_triggered: bool


class CryptoJournalResponse(BaseModel):
    count: int
    items: list[CryptoJournalItem]


class CryptoOpenPositionView(BaseModel):
    symbol: str
    side: Literal["buy", "sell"]
    qty: str
    avg_price: str
    stop_loss: str | None
    unrealised_pnl: str
    stop_loss_verified: bool


class CryptoAccountResponse(BaseModel):
    connected: bool
    configured: bool
    account_mode: str
    currency: str = "USDT"
    total: str | None = None
    available: str | None = None
    unrealised_pnl: str | None = None
    equity: str | None = None
    position_margin: str | None = None
    order_margin: str | None = None
    in_dual_mode: bool = False
    open_positions: list[CryptoOpenPositionView] = Field(default_factory=list)
    error: str | None = None


class CryptoClosePositionResponse(BaseModel):
    ok: bool
    symbol: str
    detail: str
    error: str | None = None


class CryptoFlattenResponse(BaseModel):
    ok: bool
    cancelled_orders: bool
    closed_positions: list[str]
    errors: list[str]


class _KillSwitchRequest(BaseModel):
    reason: str = Field(default="", max_length=500)


class _ClearKillSwitchRequest(BaseModel):
    """Clearing is deliberate: the word CLEAR typed exactly, and why."""

    confirmation: Literal["CLEAR"]
    reason: str = Field(max_length=500)

    @field_validator("reason")
    @classmethod
    def _reason_given(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("say why the kill switch is being cleared")
        return value.strip()


def _append_audit(path: Path, entry: dict[str, str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry) + "\n")


def _format_reason(body: _KillSwitchRequest | None) -> str:
    text = (body.reason.strip() if body else "") or ""
    return f"dashboard: {text}" if text else _DEFAULT_REASON


def _build_instruments(funding_store: ParquetFundingStore) -> list[CryptoInstrumentView]:
    views: list[CryptoInstrumentView] = []
    for inst in CRYPTO_INSTRUMENTS.values():
        rates = funding_store.read(inst.symbol)
        if rates:
            latest = rates[-1]
            latest_rate_pct: float | None = float(latest.rate * Decimal(100))
            latest_ann_pct: float | None = float(latest.annualized_pct)
            latest_time: datetime | None = latest.funding_time
        else:
            latest_rate_pct = None
            latest_ann_pct = None
            latest_time = None
        views.append(
            CryptoInstrumentView(
                symbol=inst.symbol,
                base=inst.base,
                quote=inst.quote,
                market_kind=inst.market_kind,
                min_qty=str(inst.min_qty) if inst.min_qty is not None else str(inst.min_units),
                qty_step=str(inst.qty_step) if inst.qty_step is not None else str(inst.unit_step),
                funding_interval_hours=inst.funding_interval_hours,
                latest_funding_rate_pct=latest_rate_pct,
                latest_annualized_pct=latest_ann_pct,
                latest_funding_time=latest_time,
                funding_count=len(rates),
            )
        )
    return views


def _discover_crypto_strategies(
    strategies_root: Path,
    registry: Mapping[str, BlockDefinition],
) -> list[CryptoStrategyView]:
    crypto_dir = strategies_root / "crypto"
    if not crypto_dir.is_dir():
        return []
    resolved_root = strategies_root.resolve()
    views: list[CryptoStrategyView] = []
    for path in sorted(crypto_dir.glob("*.yaml")):
        if not path.resolve().is_relative_to(resolved_root):
            continue
        rel_path = display_path(path, strategies_root)
        try:
            raw = load_spec_file(path)
        except SpecFileError as exc:
            views.append(
                CryptoStrategyView(
                    ok=False,
                    errors=[str(exc)],
                    name=path.stem,
                    pairs=[],
                    timeframe=None,
                    direction=None,
                    tunable_count=0,
                    source="",
                    path=rel_path,
                )
            )
            continue

        report = validate_spec(raw, registry, CRYPTO_INSTRUMENTS)
        spec = report.spec
        if spec is not None:
            views.append(
                CryptoStrategyView(
                    ok=report.ok,
                    errors=list(report.errors),
                    name=spec.name,
                    pairs=list(spec.pairs),
                    timeframe=str(spec.timeframe),
                    direction=spec.direction,
                    tunable_count=len(spec.tunable),
                    source=spec.source,
                    path=rel_path,
                )
            )
        else:
            raw_name = raw.get("name") if isinstance(raw, dict) else None
            name = raw_name if isinstance(raw_name, str) and raw_name else path.stem
            views.append(
                CryptoStrategyView(
                    ok=False,
                    errors=list(report.errors),
                    name=name,
                    pairs=[],
                    timeframe=None,
                    direction=None,
                    tunable_count=0,
                    source="",
                    path=rel_path,
                )
            )
    return views


def _engage_flag(
    flag: Path,
    body: _KillSwitchRequest | None,
    now: datetime,
    audit_path: Path,
    event: str,
) -> KillSwitchState:
    reason = _format_reason(body)
    if write_flag(flag, reason, now):
        _append_audit(
            audit_path,
            {"time": now.isoformat(), "event": event, "reason": reason},
        )
    return kill_switch_state(flag)


def _clear_flag(
    flag: Path,
    body: _ClearKillSwitchRequest,
    now: datetime,
    audit_path: Path,
    event: str,
) -> KillSwitchState:
    if flag_engaged(flag):
        flag.unlink(missing_ok=True)
        _append_audit(
            audit_path,
            {"time": now.isoformat(), "event": event, "reason": body.reason},
        )
    return kill_switch_state(flag)


def _policy_summary(policy: CryptoRiskPolicy) -> CryptoPolicySummary:
    return CryptoPolicySummary(
        account_mode=policy.account_mode,
        allowed_pairs=list(policy.allowed_pairs),
        risk_pct=float(policy.per_trade.risk_pct),
        max_risk_pct=float(policy.per_trade.max_risk_pct),
        default_leverage=float(policy.leverage.default_leverage),
        max_leverage=float(policy.leverage.max_leverage),
        daily_loss_pct=float(policy.loss_limits.daily_loss_pct),
        weekly_loss_pct=float(policy.loss_limits.weekly_loss_pct),
        max_drawdown_pct=float(policy.loss_limits.max_drawdown_pct),
        max_open_positions=policy.exposure.max_open_positions,
        max_group_risk_pct=float(policy.exposure.max_group_risk_pct),
    )


def _stop_loss_verified(pos: CryptoOpenPosition) -> bool:
    return (
        pos.stop_loss is not None
        and pos.stop_loss > 0
        and pos.avg_price > 0
        and pos.side.sign * (pos.avg_price - pos.stop_loss) > 0
    )


def crypto_router(
    *,
    data_root: Path,
    strategies_root: Path,
    registry_factory: Callable[[], Mapping[str, BlockDefinition]],
    forex_flag: Path,
    crypto_flag: Path,
    global_flag: Callable[[], Path],
    audit_path: Path,
    crypto_journal_path: Path,
    clock: Callable[[], datetime],
    jobs: JobManager,
    write: Callable[..., None],
    crypto_policy_loader: Callable[[], CryptoRiskPolicy] = load_crypto_risk_policy,
    gateio_factory: Callable[[], GatePublicMarketData] = GatePublicMarketData,
    crypto_stream_factory: CryptoTickStreamFactory | None = None,
    gateio_preflight_factory: Callable[[GateCredentials], GateBroker] | None = None,
    env_path: Path = REPO_ROOT / ".env",
) -> APIRouter:
    router = APIRouter()
    funding_store = ParquetFundingStore(data_root)
    bar_store = ParquetBarStore(data_root)
    decision_journal = JsonlCryptoDecisionJournal(crypto_journal_path)
    stream_fn: CryptoTickStreamFactory = crypto_stream_factory or _default_crypto_stream

    @router.get("/api/crypto/status")
    def get_crypto_status() -> CryptoStatusResponse:
        ks_crypto = kill_switch_state(crypto_flag)
        ks_forex = kill_switch_state(forex_flag)
        ks_global = kill_switch_state(global_flag())
        mode: Literal["paper", "testnet", "live"] = "paper"
        policy_summary: CryptoPolicySummary | None = None
        policy_error: str | None = None
        try:
            loaded = crypto_policy_loader()
            mode = loaded.account_mode
            policy_summary = _policy_summary(loaded)
        except CryptoRiskPolicyError as exc:
            mode = "paper"
            policy_summary = None
            policy_error = str(exc)
        return CryptoStatusResponse(
            mode=mode,
            policy=policy_summary,
            policy_error=policy_error,
            kill_switch=ks_crypto,
            forex_kill_switch=ks_forex,
            global_kill_switch=ks_global,
            effective_killed=ks_crypto.engaged or ks_global.engaged,
            instruments=_build_instruments(funding_store),
            strategies=_discover_crypto_strategies(strategies_root, registry_factory()),
        )

    @router.get("/api/crypto/funding")
    def get_crypto_funding(
        symbol: str = "BTCUSDT",
        limit: Annotated[int, Query(ge=1, le=500)] = 50,
    ) -> CryptoFundingResponse:
        sym = symbol.strip().upper()
        if sym not in CRYPTO_INSTRUMENTS:
            raise HTTPException(status_code=422, detail=f"unknown crypto symbol {symbol!r}")
        rates = funding_store.read(sym)
        if not rates:
            return CryptoFundingResponse(
                symbol=sym,
                count=0,
                latest_rate_pct=None,
                latest_annualized_pct=None,
                avg_annualized_pct=None,
                items=[],
            )
        latest = rates[-1]
        avg_ann = sum((r.annualized_pct for r in rates), Decimal(0)) / Decimal(len(rates))
        newest_first = list(reversed(rates))[:limit]
        return CryptoFundingResponse(
            symbol=sym,
            count=len(rates),
            latest_rate_pct=float(latest.rate * Decimal(100)),
            latest_annualized_pct=float(latest.annualized_pct),
            avg_annualized_pct=float(avg_ann),
            items=[
                CryptoFundingItem(
                    funding_time=r.funding_time,
                    rate=str(r.rate),
                    rate_pct=float(r.rate * Decimal(100)),
                    annualized_pct=float(r.annualized_pct),
                )
                for r in newest_first
            ],
        )

    @router.get("/api/crypto/bars")
    def get_crypto_bars(
        symbol: str = "BTCUSDT",
        timeframe: Literal["M15", "H1", "H4", "D1"] = "H4",
        limit: Annotated[int, Query(ge=1, le=2000)] = 500,
        source: Literal["stored", "live"] = "stored",
    ) -> CryptoBarsResponse:
        sym = symbol.strip().upper()
        inst = CRYPTO_INSTRUMENTS.get(sym)
        if inst is None:
            raise HTTPException(status_code=422, detail=f"unknown crypto symbol {symbol!r}")

        tf = Timeframe(timeframe)
        actual_source: Literal["live", "stored"] = source
        warning: str | None = None

        if source == "live":
            category: GateCategory = "spot" if inst.market_kind == "crypto_spot" else "linear"
            try:
                frame = gateio_factory().fetch_klines(
                    sym, tf, limit=min(limit, 1000), category=category
                )
            except GateMarketDataError as exc:
                actual_source = "stored"
                frame = bar_store.read(sym, tf).tail(limit)
                if frame.empty:
                    warning = f"Live Gate.io feed unavailable ({exc})."
                else:
                    warning = f"Live Gate.io feed unavailable ({exc}); showing stored bars."
        else:
            frame = bar_store.read(sym, tf).tail(limit)

        if frame.empty:
            return CryptoBarsResponse(
                symbol=sym,
                timeframe=timeframe,
                digits=inst.digits,
                source=actual_source,
                warning=warning,
                count=0,
                bars=[],
            )
        times = pd.DatetimeIndex(frame.index)
        opens = frame["bid_open"].to_numpy()
        highs = frame["bid_high"].to_numpy()
        lows = frame["bid_low"].to_numpy()
        closes = frame["bid_close"].to_numpy()
        volumes = frame["volume"].to_numpy()
        digits = inst.digits
        bars = [
            BarView(
                time=times[i].to_pydatetime(),
                open=f"{float(opens[i]):.{digits}f}",
                high=f"{float(highs[i]):.{digits}f}",
                low=f"{float(lows[i]):.{digits}f}",
                close=f"{float(closes[i]):.{digits}f}",
                volume=(
                    max(0, round(float(volumes[i]))) if math.isfinite(float(volumes[i])) else 0
                ),
            )
            for i in range(len(frame))
        ]
        return CryptoBarsResponse(
            symbol=sym,
            timeframe=timeframe,
            digits=digits,
            source=actual_source,
            warning=warning,
            count=len(bars),
            bars=bars,
        )

    @router.get("/api/crypto/stream")
    async def stream_crypto_ticks(
        request: Request,
        symbol: Annotated[str, Query()] = "BTCUSDT",
    ) -> StreamingResponse:
        sym = symbol.strip().upper()
        inst = CRYPTO_INSTRUMENTS.get(sym)

        async def event_gen() -> AsyncIterator[str]:
            if inst is None:
                payload = json.dumps({"error": f"Unknown crypto symbol {sym}"})
                yield f"event: status\ndata: {payload}\n\n"
                return

            category: GateCategory = "spot" if inst.market_kind == "crypto_spot" else "linear"
            precision = inst.digits
            connected_payload = json.dumps({"state": "connected", "symbol": sym})
            yield f"event: status\ndata: {connected_payload}\n\n"

            retrying = False
            stream = stream_fn(sym, category, request.is_disconnected)
            try:
                async for item in stream:
                    if await request.is_disconnected():
                        break
                    if isinstance(item, GateMarketDataError):
                        retrying = True
                        retry_payload = json.dumps({"state": "retrying", "error": str(item)})
                        yield f"event: status\ndata: {retry_payload}\n\n"
                    else:
                        if retrying:
                            yield f"event: status\ndata: {connected_payload}\n\n"
                            retrying = False
                        tick_payload = json.dumps(
                            {
                                "time": iso_utc(item.time),
                                "last": f"{item.last:.{precision}f}",
                                "bid": (
                                    f"{item.bid:.{precision}f}" if item.bid is not None else None
                                ),
                                "ask": (
                                    f"{item.ask:.{precision}f}" if item.ask is not None else None
                                ),
                            }
                        )
                        yield f"event: tick\ndata: {tick_payload}\n\n"
            except asyncio.CancelledError:
                return
            except Exception as exc:
                err_payload = json.dumps({"state": "error", "error": str(exc)})
                yield f"event: status\ndata: {err_payload}\n\n"
                return
            finally:
                aclose = getattr(stream, "aclose", None)
                if callable(aclose):
                    await aclose()

        return StreamingResponse(
            event_gen(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    @router.get("/api/crypto/journal")
    def get_crypto_journal(
        limit: Annotated[int, Query(ge=1, le=500)] = 50,
        outcome: Literal["filled", "dry_run", "rejected", "emergency_closed"] | None = None,
        symbol: str | None = None,
    ) -> CryptoJournalResponse:
        sym: str | None = None
        if symbol is not None and symbol.strip():
            sym = symbol.strip().upper()
            if sym not in CRYPTO_INSTRUMENTS:
                raise HTTPException(status_code=422, detail=f"unknown crypto symbol {symbol!r}")

        entries = decision_journal.read_all()
        if outcome is not None:
            entries = tuple(e for e in entries if e.outcome == outcome)
        if sym is not None:
            entries = tuple(e for e in entries if e.symbol == sym)

        total = len(entries)
        sliced = entries[:limit]
        return CryptoJournalResponse(
            count=total,
            items=[
                CryptoJournalItem(
                    time=e.time,
                    strategy=e.strategy,
                    symbol=e.symbol,
                    side=e.side.value,
                    client_order_id=e.client_order_id,
                    outcome=e.outcome,
                    qty=str(e.qty),
                    entry_price=str(e.entry_price),
                    stop_loss=str(e.stop_loss),
                    bull_case=e.bull_case,
                    bear_case=e.bear_case,
                    reasons=list(e.reasons),
                    kill_switch_triggered=e.kill_switch_triggered,
                )
                for e in sliced
            ],
        )

    @router.post("/api/crypto/fetch", dependencies=[Depends(write)])
    def start_crypto_fetch(body: CryptoFetchParams) -> Job:
        """Queue a Gate.io public market-data fetch job."""
        return jobs.submit(CryptoFetchJob(kind="crypto_fetch", params=body))

    @router.post("/api/crypto/backtest", dependencies=[Depends(write)])
    def start_crypto_backtest(body: CryptoBacktestParams) -> Job:
        """Queue a crypto strategy backtest job (Strategies A & C)."""
        try:
            return jobs.submit(CryptoBacktestJob(kind="crypto_backtest", params=body))
        except ValueError as e:
            raise HTTPException(status_code=422, detail=str(e)) from e

    @router.post("/api/crypto/funding-capture", dependencies=[Depends(write)])
    def start_crypto_funding_capture(body: CryptoFundingCaptureParams) -> Job:
        """Queue a Strategy B spot+perp funding-rate capture backtest job."""
        try:
            return jobs.submit(CryptoFundingCaptureJob(kind="crypto_funding_capture", params=body))
        except ValueError as e:
            raise HTTPException(status_code=422, detail=str(e)) from e

    @router.get("/api/crypto/account")
    def get_crypto_account() -> CryptoAccountResponse:
        """Read-only Gate.io testnet balance and open positions with stop-loss status."""
        try:
            loaded = crypto_policy_loader()
        except CryptoRiskPolicyError as exc:
            return CryptoAccountResponse(
                connected=False,
                configured=False,
                account_mode="paper",
                error=str(exc),
            )

        if loaded.account_mode == "live":
            return CryptoAccountResponse(
                connected=False,
                configured=False,
                account_mode="live",
                error="Testnet account view refuses live mode",
            )

        env = read_dotenv(env_path)
        api_key = env.get("GATE_TESTNET_API_KEY", "").strip()
        api_secret = env.get("GATE_TESTNET_API_SECRET", "").strip()
        if not api_key or not api_secret:
            return CryptoAccountResponse(
                connected=False,
                configured=False,
                account_mode=loaded.account_mode,
                error="Set GATE_TESTNET_API_KEY and GATE_TESTNET_API_SECRET in .env",
            )

        creds = GateCredentials(api_key=api_key, api_secret=api_secret)
        broker = (
            gateio_preflight_factory(creds)
            if gateio_preflight_factory is not None
            else GateBroker(account_mode="testnet", credentials=creds, timeout=10.0)
        )
        if broker.account_mode == "live":
            return CryptoAccountResponse(
                connected=False,
                configured=True,
                account_mode="live",
                error="Testnet account view refuses live mode",
            )
        try:
            snapshot = broker.account_snapshot()
            positions = broker.open_positions("linear")
        except GateBrokerError as exc:
            return CryptoAccountResponse(
                connected=False,
                configured=True,
                account_mode=loaded.account_mode,
                error=scrub_credentials(str(exc), api_secret, api_key),
            )

        return CryptoAccountResponse(
            connected=True,
            configured=True,
            account_mode=loaded.account_mode,
            currency=snapshot.currency,
            total=str(snapshot.total),
            available=str(snapshot.available),
            unrealised_pnl=str(snapshot.unrealised_pnl),
            equity=str(snapshot.equity),
            position_margin=str(snapshot.position_margin),
            order_margin=str(snapshot.order_margin),
            in_dual_mode=snapshot.in_dual_mode,
            open_positions=[
                CryptoOpenPositionView(
                    symbol=pos.symbol,
                    side="buy" if pos.side.value == "buy" else "sell",
                    qty=str(pos.qty),
                    avg_price=str(pos.avg_price),
                    stop_loss=str(pos.stop_loss) if pos.stop_loss is not None else None,
                    unrealised_pnl=str(pos.unrealised_pnl),
                    stop_loss_verified=_stop_loss_verified(pos),
                )
                for pos in positions
            ],
            error=None,
        )

    @router.post("/api/crypto/run-step", dependencies=[Depends(write)])
    def start_crypto_run_step(body: CryptoRunStepParams) -> Job:
        """Queue one deterministic dry-run or testnet crypto execution cycle."""
        try:
            return jobs.submit(CryptoRunStepJob(kind="crypto_run_step", params=body))
        except ValueError as e:
            raise HTTPException(status_code=422, detail=str(e)) from e

    @router.post("/api/crypto/validate", dependencies=[Depends(write)])
    def start_crypto_validate(body: CryptoValidateParams) -> Job:
        """Queue a walk-forward, Monte Carlo, and red-team stress validation job."""
        try:
            return jobs.submit(CryptoValidateJob(kind="crypto_validate", params=body))
        except ValueError as e:
            raise HTTPException(status_code=422, detail=str(e)) from e

    @router.post("/api/crypto/positions/flatten", dependencies=[Depends(write)])
    def flatten_crypto_positions() -> CryptoFlattenResponse:
        """Cancel all open Gate.io testnet orders/stops and close all open futures positions."""
        try:
            loaded = crypto_policy_loader()
        except CryptoRiskPolicyError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc

        if loaded.account_mode == "live":
            raise HTTPException(status_code=403, detail="Emergency flatten refuses live mode")
        if loaded.account_mode != "testnet":
            raise HTTPException(
                status_code=403,
                detail=(
                    f"Emergency flatten requires account_mode=testnet "
                    f"(current: {loaded.account_mode})"
                ),
            )

        env = read_dotenv(env_path)
        api_key = env.get("GATE_TESTNET_API_KEY", "").strip()
        api_secret = env.get("GATE_TESTNET_API_SECRET", "").strip()
        if not api_key or not api_secret:
            return CryptoFlattenResponse(
                ok=False,
                cancelled_orders=False,
                closed_positions=[],
                errors=["Set GATE_TESTNET_API_KEY and GATE_TESTNET_API_SECRET in .env"],
            )

        creds = GateCredentials(api_key=api_key, api_secret=api_secret)
        broker = (
            gateio_preflight_factory(creds)
            if gateio_preflight_factory is not None
            else GateBroker(account_mode="testnet", credentials=creds, timeout=15.0)
        )
        if broker.account_mode == "live":
            raise HTTPException(status_code=403, detail="Emergency flatten refuses live mode")

        try:
            broker.verify_api_key()
            report = broker.emergency_cancel_and_close_all("linear")
        except GateBrokerError as exc:
            return CryptoFlattenResponse(
                ok=False,
                cancelled_orders=False,
                closed_positions=[],
                errors=[scrub_credentials(str(exc), api_secret, api_key)],
            )

        scrubbed_errors = [scrub_credentials(e, api_secret, api_key) for e in report.errors]
        _append_audit(
            audit_path,
            {
                "time": clock().isoformat(),
                "event": "crypto_positions_flattened",
                "closed": ",".join(report.closed_positions),
            },
        )
        return CryptoFlattenResponse(
            ok=len(scrubbed_errors) == 0,
            cancelled_orders=report.cancelled_orders,
            closed_positions=list(report.closed_positions),
            errors=scrubbed_errors,
        )

    @router.post("/api/crypto/positions/{symbol}/close", dependencies=[Depends(write)])
    def close_crypto_position(symbol: str) -> CryptoClosePositionResponse:
        """Cancel open orders/stops and close a single Gate.io testnet futures position."""
        sym = symbol.strip().upper()
        if sym not in ("BTCUSDT", "ETHUSDT"):
            raise HTTPException(
                status_code=422,
                detail=f"unsupported crypto futures symbol {symbol!r}",
            )

        try:
            loaded = crypto_policy_loader()
        except CryptoRiskPolicyError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc

        if loaded.account_mode == "live":
            raise HTTPException(status_code=403, detail="Manual position close refuses live mode")
        if loaded.account_mode != "testnet":
            raise HTTPException(
                status_code=403,
                detail=(
                    f"Manual position close requires account_mode=testnet "
                    f"(current: {loaded.account_mode})"
                ),
            )

        env = read_dotenv(env_path)
        api_key = env.get("GATE_TESTNET_API_KEY", "").strip()
        api_secret = env.get("GATE_TESTNET_API_SECRET", "").strip()
        if not api_key or not api_secret:
            return CryptoClosePositionResponse(
                ok=False,
                symbol=sym,
                detail="Gate.io testnet credentials not configured",
                error="Set GATE_TESTNET_API_KEY and GATE_TESTNET_API_SECRET in .env",
            )

        creds = GateCredentials(api_key=api_key, api_secret=api_secret)
        broker = (
            gateio_preflight_factory(creds)
            if gateio_preflight_factory is not None
            else GateBroker(account_mode="testnet", credentials=creds, timeout=15.0)
        )
        if broker.account_mode == "live":
            raise HTTPException(status_code=403, detail="Manual position close refuses live mode")

        try:
            broker.verify_api_key()
            broker.close_position(sym)
        except GateBrokerError as exc:
            return CryptoClosePositionResponse(
                ok=False,
                symbol=sym,
                detail=f"Failed to close {sym}",
                error=scrub_credentials(str(exc), api_secret, api_key),
            )

        _append_audit(
            audit_path,
            {
                "time": clock().isoformat(),
                "event": "crypto_position_closed",
                "symbol": sym,
            },
        )
        return CryptoClosePositionResponse(
            ok=True,
            symbol=sym,
            detail=f"Closed {sym} position and cancelled open orders",
            error=None,
        )

    @router.post("/api/crypto/preflight", dependencies=[Depends(write)])
    def run_crypto_preflight() -> CryptoPreflightResponse:
        """Verify Gate.io testnet API key hygiene (trade-only, zero withdrawal permissions)."""
        checks: list[CryptoPreflightCheck] = []
        try:
            loaded = crypto_policy_loader()
        except CryptoRiskPolicyError as exc:
            msg = str(exc)
            checks.append(CryptoPreflightCheck(name="policy", ok=False, detail=msg))
            return CryptoPreflightResponse(
                ok=False,
                configured=False,
                account_mode="paper",
                checks=checks,
                error=msg,
            )

        if loaded.account_mode == "live":
            msg = "Testnet preflight refuses live mode"
            checks.append(CryptoPreflightCheck(name="policy", ok=False, detail=msg))
            return CryptoPreflightResponse(
                ok=False,
                configured=False,
                account_mode="live",
                checks=checks,
                error=msg,
            )

        checks.append(
            CryptoPreflightCheck(
                name="policy", ok=True, detail=f"account_mode={loaded.account_mode}"
            )
        )

        env = read_dotenv(env_path)
        api_key = env.get("GATE_TESTNET_API_KEY", "").strip()
        api_secret = env.get("GATE_TESTNET_API_SECRET", "").strip()
        if not api_key or not api_secret:
            msg = "Set GATE_TESTNET_API_KEY and GATE_TESTNET_API_SECRET in .env"
            checks.append(CryptoPreflightCheck(name="credentials", ok=False, detail=msg))
            return CryptoPreflightResponse(
                ok=False,
                configured=False,
                account_mode=loaded.account_mode,
                checks=checks,
                error=msg,
            )

        checks.append(
            CryptoPreflightCheck(
                name="credentials", ok=True, detail="Gate.io testnet API key configured"
            )
        )
        creds = GateCredentials(api_key=api_key, api_secret=api_secret)
        broker = (
            gateio_preflight_factory(creds)
            if gateio_preflight_factory is not None
            else GateBroker(account_mode="testnet", credentials=creds)
        )
        try:
            perms = broker.verify_api_key()
        except GatePermissionError as exc:
            msg = scrub_credentials(str(exc), api_secret, api_key)
            has_withdrawal = "withdrawal" in msg.lower() or "transfer" in msg.lower()
            checks.append(CryptoPreflightCheck(name="api_key_permissions", ok=False, detail=msg))
            return CryptoPreflightResponse(
                ok=False,
                configured=True,
                account_mode=loaded.account_mode,
                has_withdrawal_permission=has_withdrawal,
                checks=checks,
                error=msg,
            )
        except GateBrokerError as exc:
            msg = scrub_credentials(str(exc), api_secret, api_key)
            checks.append(CryptoPreflightCheck(name="api_key_permissions", ok=False, detail=msg))
            return CryptoPreflightResponse(
                ok=False,
                configured=True,
                account_mode=loaded.account_mode,
                checks=checks,
                error=msg,
            )

        checks.append(
            CryptoPreflightCheck(
                name="api_key_permissions",
                ok=True,
                detail=(
                    f"trade-only verified (contract={perms.has_contract_trade}, "
                    f"spot={perms.has_spot_trade}, withdrawal=False)"
                ),
            )
        )
        return CryptoPreflightResponse(
            ok=True,
            configured=True,
            account_mode=loaded.account_mode,
            has_contract_trade=perms.has_contract_trade,
            has_spot_trade=perms.has_spot_trade,
            has_withdrawal_permission=False,
            checks=checks,
            error=None,
        )

    @router.post("/api/forex/kill-switch")
    def engage_forex_kill_switch(body: _KillSwitchRequest | None = None) -> KillSwitchState:
        """Engage the Forex kill switch (runtime/KILL_FOREX). One-click, idempotent."""
        return _engage_flag(forex_flag, body, clock(), audit_path, "forex_kill_switch_engaged")

    @router.post("/api/forex/kill-switch/clear", dependencies=[Depends(write)])
    def clear_forex_kill_switch(body: _ClearKillSwitchRequest) -> KillSwitchState:
        """Clear the Forex kill switch (requires CLEAR + reason). Does not touch global KILL."""
        return _clear_flag(forex_flag, body, clock(), audit_path, "forex_kill_switch_cleared")

    @router.post("/api/crypto/kill-switch")
    def engage_crypto_kill_switch(body: _KillSwitchRequest | None = None) -> KillSwitchState:
        """Engage the crypto kill switch (runtime/KILL_CRYPTO). One-click, idempotent."""
        return _engage_flag(crypto_flag, body, clock(), audit_path, "crypto_kill_switch_engaged")

    @router.post("/api/crypto/kill-switch/clear", dependencies=[Depends(write)])
    def clear_crypto_kill_switch(body: _ClearKillSwitchRequest) -> KillSwitchState:
        """Clear the crypto kill switch (requires CLEAR + reason). Does not touch global KILL."""
        return _clear_flag(crypto_flag, body, clock(), audit_path, "crypto_kill_switch_cleared")

    @router.post("/api/kill-switch/global")
    def engage_global_kill_switch(body: _KillSwitchRequest | None = None) -> KillSwitchState:
        """Engage the global kill switch (runtime/KILL). One-click, works without desk.db."""
        return _engage_flag(global_flag(), body, clock(), audit_path, "global_kill_switch_engaged")

    @router.post("/api/kill-switch/global/clear", dependencies=[Depends(write)])
    def clear_global_kill_switch(body: _ClearKillSwitchRequest) -> KillSwitchState:
        """Clear the global kill switch (requires CLEAR + reason)."""
        return _clear_flag(global_flag(), body, clock(), audit_path, "global_kill_switch_cleared")

    return router
