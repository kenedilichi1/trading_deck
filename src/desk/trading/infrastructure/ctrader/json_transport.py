"""cTrader Open API `CTraderTransport` using unframed JSON-over-SSL on port 5036.

Host is selected strictly from `RiskPolicy.account_mode` via `resolve_host`.
All wire errors are mapped to TransportRejectedError / TransportDuplicateError /
TransportTimeoutError so CTraderBroker enforces Rule 5 and Rule 6 uniformly.
"""

import contextlib
import socket
import ssl
import threading
import time as monotonic_time
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any, Final

from desk.shared.domain.primitives import Side
from desk.trading.infrastructure.ctrader.accounts import (
    JSON_PORT,
    PAYLOAD_APP_AUTH_REQ,
    PAYLOAD_APP_AUTH_RES,
    PAYLOAD_HEARTBEAT,
    PAYLOAD_OA_ERROR_RES,
    AccountDiscoveryError,
    _recv_frame,
    _send_frame,
    fetch_account_list,
)
from desk.trading.infrastructure.ctrader.config import (
    AccountModeMismatchError,
    CTraderConfig,
    resolve_host,
)
from desk.trading.infrastructure.ctrader.market_feed import (
    PAYLOAD_ACCOUNT_AUTH_REQ,
    PAYLOAD_ACCOUNT_AUTH_RES,
    PAYLOAD_SPOT_EVENT,
    PAYLOAD_SUBSCRIBE_SPOTS_REQ,
    PAYLOAD_SUBSCRIBE_SPOTS_RES,
    PAYLOAD_SYMBOLS_LIST_REQ,
    PAYLOAD_SYMBOLS_LIST_RES,
    decode_spot_event,
)
from desk.trading.infrastructure.ctrader.transport import (
    RawAccountInfo,
    RawDeal,
    RawOrderRecord,
    RawPosition,
    RawSpotQuote,
    RawSymbolSpec,
    TransportDuplicateError,
    TransportRejectedError,
    TransportTimeoutError,
)

PAYLOAD_NEW_ORDER_REQ: Final[int] = 2106
PAYLOAD_AMEND_SLTP_REQ: Final[int] = 2110
PAYLOAD_CLOSE_POS_REQ: Final[int] = 2111
PAYLOAD_SYMBOL_BY_ID_REQ: Final[int] = 2116
PAYLOAD_SYMBOL_BY_ID_RES: Final[int] = 2117
PAYLOAD_TRADER_REQ: Final[int] = 2121
PAYLOAD_TRADER_RES: Final[int] = 2122
PAYLOAD_RECONCILE_REQ: Final[int] = 2124
PAYLOAD_RECONCILE_RES: Final[int] = 2125
PAYLOAD_EXECUTION_EVENT: Final[int] = 2126
PAYLOAD_UNSUBSCRIBE_SPOTS_REQ: Final[int] = 2129
PAYLOAD_DEAL_LIST_REQ: Final[int] = 2133
PAYLOAD_DEAL_LIST_RES: Final[int] = 2134
PAYLOAD_UNREALISED_PNL_REQ: Final[int] = 2187
PAYLOAD_UNREALISED_PNL_RES: Final[int] = 2188

_REJECTED_EXEC_TYPES: Final[frozenset[object]] = frozenset(
    {4, 6, 7, "ORDER_CANCELLED", "ORDER_EXPIRED", "ORDER_REJECTED"}
)
_SIDE_TO_OA: Final[dict[Side, int]] = {Side.BUY: 1, Side.SELL: 2}
_OA_TO_SIDE: Final[dict[int, Side]] = {1: Side.BUY, 2: Side.SELL}
_MARKET_ORDER_TYPE: Final[int] = 1
_RECONCILE_DEAL_LOOKBACK: Final[timedelta] = timedelta(days=30)


def _to_decimal_or_none(raw: object) -> Decimal | None:
    if raw is None:
        return None
    return Decimal(str(raw))


def _raise_oa_error(payload: Any) -> None:
    code = str(payload.get("errorCode", "UNKNOWN")) if isinstance(payload, dict) else "UNKNOWN"
    desc = str(payload.get("description", "")) if isinstance(payload, dict) else ""
    if "DUPLICATE" in code.upper():
        raise TransportDuplicateError(f"{code}: {desc}".strip())
    raise TransportRejectedError(f"{code}: {desc}".strip())


def parse_trader_account(
    message: dict[str, Any],
    *,
    is_live: bool,
    currency: str = "USD",
    unrealised_pnl_scaled: int = 0,
) -> RawAccountInfo:
    payload = message.get("payload", {})
    trader = payload.get("trader", {}) if isinstance(payload, dict) else {}
    balance_scaled = int(trader.get("balance", 0))
    return RawAccountInfo(
        account_id=int(trader["ctidTraderAccountId"]),
        is_live=is_live,
        balance_scaled=balance_scaled,
        equity_scaled=balance_scaled + unrealised_pnl_scaled,
        money_digits=int(trader.get("moneyDigits", 2)),
        currency=currency,
        leverage_in_cents=int(trader.get("leverageInCents", 0)),
    )


def parse_unrealised_pnl(message: dict[str, Any]) -> int:
    """Sum `netUnrealizedPnL` (falling back to `grossUnrealizedPnL`) across open positions.

    Fails closed if an entry omits both fields so equity is never silently overstated.
    """
    payload = message.get("payload", {})
    items = payload.get("positionUnrealizedPnL", []) if isinstance(payload, dict) else []
    total = 0
    for item in items:
        if not isinstance(item, dict):
            continue
        raw = item.get("netUnrealizedPnL")
        if raw is None:
            raw = item.get("grossUnrealizedPnL")
        if raw is None:
            raise TransportRejectedError("positionUnrealizedPnL entry missing net and gross PnL")
        total += int(raw)
    return total


def parse_symbol_spec(message: dict[str, Any], symbol: str) -> RawSymbolSpec:
    payload = message.get("payload", {})
    items = payload.get("symbol", []) if isinstance(payload, dict) else []
    if not items or not isinstance(items[0], dict):
        raise TransportRejectedError(f"missing symbol spec for {symbol}")
    item = items[0]
    return RawSymbolSpec(
        symbol=symbol.upper(),
        symbol_id=int(item["symbolId"]),
        digits=int(item.get("digits", 5)),
        pip_position=int(item.get("pipPosition", 4)),
        lot_size_cents=int(item.get("lotSize", 10_000_000)),
        min_volume_cents=int(item.get("minVolume", 100_000)),
        step_volume_cents=int(item.get("stepVolume", 100_000)),
    )


def parse_positions(
    message: dict[str, Any],
    symbol_names_by_id: dict[int, str],
) -> tuple[RawPosition, ...]:
    payload = message.get("payload", {})
    items = payload.get("position", []) if isinstance(payload, dict) else []
    out: list[RawPosition] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        td = item.get("tradeData", {}) if isinstance(item.get("tradeData"), dict) else {}
        sym_id = int(td.get("symbolId", 0))
        sym_name = symbol_names_by_id.get(sym_id)
        if sym_name is None:
            raise TransportRejectedError(f"unmapped symbolId {sym_id} in open position")
        side_raw = int(td.get("tradeSide", 1))
        open_ms = int(td.get("openTimestamp", 0))
        out.append(
            RawPosition(
                position_id=str(item["positionId"]),
                client_id=str(td.get("label") or ""),
                symbol=sym_name,
                side=_OA_TO_SIDE.get(side_raw, Side.BUY),
                volume_cents=int(td.get("volume", 0)),
                entry_price=Decimal(str(item.get("price", 0))),
                stop_price=_to_decimal_or_none(item.get("stopLoss")),
                take_profit_price=_to_decimal_or_none(item.get("takeProfit")),
                opened_at=datetime.fromtimestamp(open_ms / 1000.0, tz=UTC),
            )
        )
    return tuple(out)


def parse_deals(
    message: dict[str, Any],
    symbol_names_by_id: dict[int, str],
    *,
    currency: str = "USD",
) -> tuple[RawDeal, ...]:
    payload = message.get("payload", {})
    items = payload.get("deal", []) if isinstance(payload, dict) else []
    out: list[RawDeal] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        sym_id = int(item.get("symbolId", 0))
        sym_name = symbol_names_by_id.get(sym_id, str(sym_id))
        close_detail = item.get("closePositionDetail")
        is_close = isinstance(close_detail, dict)
        if isinstance(close_detail, dict):
            gross = int(close_detail.get("grossProfit", 0))
            swap = int(close_detail.get("swap", 0))
            comm = int(close_detail.get("commission") or item.get("commission") or 0)
            digits = int(close_detail.get("moneyDigits") or item.get("moneyDigits") or 2)
        else:
            gross = 0
            swap = 0
            comm = int(item.get("commission", 0))
            digits = int(item.get("moneyDigits", 2))
        exec_ms = int(item.get("executionTimestamp", 0))
        out.append(
            RawDeal(
                deal_id=str(item["dealId"]),
                position_id=str(item.get("positionId", "")),
                client_id=str(item.get("label") or ""),
                symbol=sym_name,
                side=_OA_TO_SIDE.get(int(item.get("tradeSide", 1)), Side.BUY),
                volume_cents=int(item.get("volume", 0)),
                price=Decimal(str(item.get("executionPrice", 0))),
                commission_scaled=comm,
                swap_scaled=swap,
                gross_profit_scaled=gross,
                money_digits=digits,
                currency=currency,
                time=datetime.fromtimestamp(exec_ms / 1000.0, tz=UTC),
                is_close=is_close,
            )
        )
    return tuple(out)


def _check_execution_event(message: dict[str, Any]) -> None:
    payload = message.get("payload", {})
    if not isinstance(payload, dict):
        return
    exec_type = payload.get("executionType")
    error_code = payload.get("errorCode")
    if error_code:
        _raise_oa_error({"errorCode": error_code, "description": f"executionType={exec_type}"})
    if exec_type in _REJECTED_EXEC_TYPES:
        raise TransportRejectedError(f"execution rejected: executionType={exec_type}")


def _send_json_with_exact_prices(
    sock: ssl.SSLSocket,
    message: dict[str, Any],
) -> None:
    """Serialize message preserving exact Decimal price representations (no binary float drift)."""
    import json

    def _encode(obj: Any) -> Any:
        if isinstance(obj, Decimal):
            return format(obj, "f")
        raise TypeError(f"Object of type {type(obj).__name__} is not JSON serializable")

    # Emit exact numeric tokens for stopLoss / takeProfit via placeholder substitution.
    replacements: dict[str, str] = {}
    payload = message.get("payload")
    sanitized = dict(message)
    if isinstance(payload, dict):
        new_payload = dict(payload)
        for field in ("stopLoss", "takeProfit"):
            val = new_payload.get(field)
            if isinstance(val, Decimal):
                token = f"__DECIMAL_{field}__"
                replacements[f'"{token}"'] = format(val, "f")
                new_payload[field] = token
        sanitized["payload"] = new_payload
    body = json.dumps(sanitized, default=_encode)
    for quoted, exact_num in replacements.items():
        body = body.replace(quoted, exact_num)
    sock.sendall(body.encode("utf-8"))


class JsonCTraderTransport:
    """Thread-safe persistent JSON-over-SSL transport implementing `CTraderTransport`."""

    def __init__(
        self,
        config: CTraderConfig,
        *,
        currency: str = "USD",
        timeout_seconds: float = 15.0,
    ) -> None:
        self._config = config
        self._currency = currency
        self._timeout = timeout_seconds
        self._lock = threading.Lock()
        self._msg_seq = 0
        self._is_live = self._discover_is_live()
        self._symbol_ids: dict[str, int] = {}
        self._symbol_names: dict[int, str] = {}
        self._specs: dict[str, RawSymbolSpec] = {}
        self._sock: ssl.SSLSocket | None = None
        self._raw_sock: socket.socket | None = None

    def _discover_is_live(self) -> bool:
        try:
            accounts = fetch_account_list(
                account_mode=self._config.account_mode,
                client_id=self._config.client_id,
                client_secret=self._config.client_secret,
                access_token=self._config.access_token,
                timeout_seconds=self._timeout,
            )
        except AccountDiscoveryError as e:
            raise TransportTimeoutError(str(e)) from e
        for acct in accounts:
            if acct.ctid_trader_account_id == self._config.account_id:
                want_live = self._config.account_mode == "live"
                if acct.is_live != want_live:
                    actual = "live" if acct.is_live else "demo"
                    raise AccountModeMismatchError(
                        f"account_mode is {self._config.account_mode!r} but broker account "
                        f"{acct.ctid_trader_account_id} is {actual!r}"
                    )
                return acct.is_live
        raise TransportRejectedError(
            f"account_id {self._config.account_id} not found for access token"
        )

    def _next_id(self, prefix: str) -> str:
        self._msg_seq += 1
        return f"{prefix}-{self._msg_seq}"

    def _ensure_connected(self) -> ssl.SSLSocket:
        if self._sock is not None:
            return self._sock
        host, _ = resolve_host(self._config.account_mode)
        ctx = ssl.create_default_context()
        try:
            raw = socket.create_connection((host, JSON_PORT), timeout=self._timeout)
            sock = ctx.wrap_socket(raw, server_hostname=host)
            sock.settimeout(self._timeout)
        except OSError as e:
            raise TransportTimeoutError(f"failed to connect to {host}:{JSON_PORT}: {e}") from e
        self._raw_sock = raw
        self._sock = sock
        try:
            self._call(
                PAYLOAD_APP_AUTH_REQ,
                {
                    "clientId": self._config.client_id,
                    "clientSecret": self._config.client_secret,
                },
                PAYLOAD_APP_AUTH_RES,
            )
            self._call(
                PAYLOAD_ACCOUNT_AUTH_REQ,
                {
                    "ctidTraderAccountId": self._config.account_id,
                    "accessToken": self._config.access_token,
                },
                PAYLOAD_ACCOUNT_AUTH_RES,
            )
            sym_res = self._call(
                PAYLOAD_SYMBOLS_LIST_REQ,
                {
                    "ctidTraderAccountId": self._config.account_id,
                    "includeArchivedSymbols": False,
                },
                PAYLOAD_SYMBOLS_LIST_RES,
            )
            payload = sym_res.get("payload", {})
            items = payload.get("symbol", []) if isinstance(payload, dict) else []
            for item in items:
                if isinstance(item, dict) and "symbolId" in item and "symbolName" in item:
                    sid = int(item["symbolId"])
                    name = str(item["symbolName"]).strip().upper()
                    self._symbol_ids[name] = sid
                    self._symbol_names[sid] = name
        except Exception:
            self.close()
            raise
        return sock

    def _call(
        self,
        payload_type: int,
        payload: dict[str, Any],
        expected_type: int,
        *,
        exact_prices: bool = False,
    ) -> dict[str, Any]:
        sock = self._sock
        if sock is None:
            raise TransportTimeoutError("socket not connected")
        msg_id = self._next_id("req")
        envelope = {"clientMsgId": msg_id, "payloadType": payload_type, "payload": payload}
        try:
            if exact_prices:
                _send_json_with_exact_prices(sock, envelope)
            else:
                _send_frame(sock, envelope)
            deadline = monotonic_time.monotonic() + self._timeout
            while monotonic_time.monotonic() < deadline:
                msg = _recv_frame(sock)
                ptype = msg.get("payloadType")
                if ptype in (PAYLOAD_HEARTBEAT, PAYLOAD_SPOT_EVENT):
                    continue
                reply_id = msg.get("clientMsgId")
                if reply_id is not None and reply_id != msg_id:
                    continue
                if ptype == PAYLOAD_OA_ERROR_RES:
                    _raise_oa_error(msg.get("payload"))
                if ptype == expected_type:
                    if expected_type == PAYLOAD_EXECUTION_EVENT:
                        _check_execution_event(msg)
                    return msg
            raise TransportTimeoutError(f"timed out waiting for payloadType {expected_type}")
        except (OSError, AccountDiscoveryError) as e:
            self.close()
            raise TransportTimeoutError(str(e)) from e

    def close(self) -> None:
        if self._sock is not None:
            with contextlib.suppress(OSError):
                self._sock.close()
            self._sock = None
        if self._raw_sock is not None:
            with contextlib.suppress(OSError):
                self._raw_sock.close()
            self._raw_sock = None

    def _symbol_id(self, symbol: str) -> int:
        key = symbol.strip().upper()
        sid = self._symbol_ids.get(key)
        if sid is None:
            raise TransportRejectedError(f"unknown cTrader symbol {key!r}")
        return sid

    def _symbol_spec_locked(self, symbol: str) -> RawSymbolSpec:
        key = symbol.strip().upper()
        if key in self._specs:
            return self._specs[key]
        self._ensure_connected()
        sid = self._symbol_id(key)
        res = self._call(
            PAYLOAD_SYMBOL_BY_ID_REQ,
            {"ctidTraderAccountId": self._config.account_id, "symbolId": [sid]},
            PAYLOAD_SYMBOL_BY_ID_RES,
        )
        spec = parse_symbol_spec(res, key)
        self._specs[key] = spec
        return spec

    def _open_positions_locked(self) -> tuple[RawPosition, ...]:
        self._ensure_connected()
        res = self._call(
            PAYLOAD_RECONCILE_REQ,
            {"ctidTraderAccountId": self._config.account_id},
            PAYLOAD_RECONCILE_RES,
        )
        return parse_positions(res, self._symbol_names)

    def _deals_since_locked(self, since: datetime) -> tuple[RawDeal, ...]:
        from_ms = int(since.astimezone(UTC).timestamp() * 1000)
        to_ms = int(datetime.now(tz=UTC).timestamp() * 1000)
        self._ensure_connected()
        res = self._call(
            PAYLOAD_DEAL_LIST_REQ,
            {
                "ctidTraderAccountId": self._config.account_id,
                "fromTimestamp": from_ms,
                "toTimestamp": to_ms,
            },
            PAYLOAD_DEAL_LIST_RES,
        )
        return parse_deals(res, self._symbol_names, currency=self._currency)

    def account_info(self) -> RawAccountInfo:
        with self._lock:
            self._ensure_connected()
            trader_res = self._call(
                PAYLOAD_TRADER_REQ,
                {"ctidTraderAccountId": self._config.account_id},
                PAYLOAD_TRADER_RES,
            )
            positions = self._open_positions_locked()
            unrealised = 0
            if positions:
                pnl_res = self._call(
                    PAYLOAD_UNREALISED_PNL_REQ,
                    {"ctidTraderAccountId": self._config.account_id},
                    PAYLOAD_UNREALISED_PNL_RES,
                )
                unrealised = parse_unrealised_pnl(pnl_res)
            return parse_trader_account(
                trader_res,
                is_live=self._is_live,
                currency=self._currency,
                unrealised_pnl_scaled=unrealised,
            )

    def symbol_spec(self, symbol: str) -> RawSymbolSpec:
        with self._lock:
            return self._symbol_spec_locked(symbol)

    def spot_quote(self, symbol: str) -> RawSpotQuote:
        with self._lock:
            spec = self._symbol_spec_locked(symbol)
            sock = self._ensure_connected()
            self._call(
                PAYLOAD_SUBSCRIBE_SPOTS_REQ,
                {
                    "ctidTraderAccountId": self._config.account_id,
                    "symbolId": [spec.symbol_id],
                    "subscribeToSpotTimestamp": True,
                },
                PAYLOAD_SUBSCRIBE_SPOTS_RES,
            )
            try:
                deadline = monotonic_time.monotonic() + self._timeout
                bid: Decimal | None = None
                ask: Decimal | None = None
                ts = datetime.now(tz=UTC)
                while monotonic_time.monotonic() < deadline:
                    msg = _recv_frame(sock)
                    if msg.get("payloadType") == PAYLOAD_OA_ERROR_RES:
                        _raise_oa_error(msg.get("payload"))
                    if msg.get("payloadType") != PAYLOAD_SPOT_EVENT:
                        continue
                    event_payload = msg.get("payload")
                    if (
                        not isinstance(event_payload, dict)
                        or event_payload.get("symbolId") != spec.symbol_id
                    ):
                        continue
                    tick = decode_spot_event(msg, precision=spec.digits)
                    if tick is None:
                        continue
                    if tick.bid is not None:
                        bid = tick.bid
                    if tick.ask is not None:
                        ask = tick.ask
                    ts = tick.time
                    if bid is not None and ask is not None:
                        return RawSpotQuote(symbol=spec.symbol, bid=bid, ask=ask, time=ts)
                raise TransportTimeoutError(f"timed out waiting for spot quote for {spec.symbol}")
            finally:
                with contextlib.suppress(OSError):
                    _send_frame(
                        sock,
                        {
                            "clientMsgId": self._next_id("unsub"),
                            "payloadType": PAYLOAD_UNSUBSCRIBE_SPOTS_REQ,
                            "payload": {
                                "ctidTraderAccountId": self._config.account_id,
                                "symbolId": [spec.symbol_id],
                            },
                        },
                    )

    def open_positions(self) -> tuple[RawPosition, ...]:
        with self._lock:
            return self._open_positions_locked()

    def deals_since(self, since: datetime) -> tuple[RawDeal, ...]:
        with self._lock:
            return self._deals_since_locked(since)

    def order_by_client_id(self, client_id: str) -> RawOrderRecord | None:
        with self._lock:
            for pos in self._open_positions_locked():
                if pos.client_id == client_id:
                    return RawOrderRecord(
                        client_id=client_id, position_id=pos.position_id, status="open"
                    )
            since = datetime.now(tz=UTC) - _RECONCILE_DEAL_LOOKBACK
            for deal in reversed(self._deals_since_locked(since)):
                if deal.client_id == client_id and deal.is_close:
                    return RawOrderRecord(
                        client_id=client_id, position_id=deal.position_id, status="closed"
                    )
            return None

    def place_market_order(
        self,
        *,
        client_id: str,
        symbol: str,
        side: Side,
        volume_cents: int,
        relative_stop_loss: int,
        relative_take_profit: int | None,
    ) -> RawPosition:
        if relative_stop_loss <= 0:
            raise TransportRejectedError(
                f"every market order must include positive relative_stop_loss "
                f"(got {relative_stop_loss})"
            )
        with self._lock:
            spec = self._symbol_spec_locked(symbol)
            payload: dict[str, Any] = {
                "ctidTraderAccountId": self._config.account_id,
                "symbolId": spec.symbol_id,
                "orderType": _MARKET_ORDER_TYPE,
                "tradeSide": _SIDE_TO_OA[side],
                "volume": volume_cents,
                "relativeStopLoss": relative_stop_loss,
                "label": client_id,
            }
            if relative_take_profit is not None:
                payload["relativeTakeProfit"] = relative_take_profit
            self._ensure_connected()
            self._call(PAYLOAD_NEW_ORDER_REQ, payload, PAYLOAD_EXECUTION_EVENT)
            for pos in self._open_positions_locked():
                if pos.client_id == client_id:
                    return pos
            raise TransportTimeoutError(f"order {client_id!r} sent but position not yet visible")

    def amend_position_sltp(
        self,
        *,
        position_id: str,
        stop_price: Decimal | None,
        take_profit_price: Decimal | None,
    ) -> RawPosition:
        if stop_price is None or not stop_price.is_finite() or stop_price <= 0:
            raise TransportRejectedError(
                f"amend_position_sltp requires a valid stop_price (got {stop_price!r})"
            )
        payload: dict[str, Any] = {
            "ctidTraderAccountId": self._config.account_id,
            "positionId": int(position_id),
            "stopLoss": stop_price,
        }
        if take_profit_price is not None:
            payload["takeProfit"] = take_profit_price
        with self._lock:
            self._ensure_connected()
            self._call(PAYLOAD_AMEND_SLTP_REQ, payload, PAYLOAD_EXECUTION_EVENT, exact_prices=True)
            for pos in self._open_positions_locked():
                if pos.position_id == position_id:
                    return pos
            raise TransportRejectedError(f"position {position_id} no longer open after SL/TP amend")

    def close_position(self, position_id: str) -> RawDeal:
        with self._lock:
            target = next(
                (p for p in self._open_positions_locked() if p.position_id == position_id),
                None,
            )
            if target is None:
                raise TransportRejectedError(f"unknown open position {position_id}")
            self._call(
                PAYLOAD_CLOSE_POS_REQ,
                {
                    "ctidTraderAccountId": self._config.account_id,
                    "positionId": int(position_id),
                    "volume": target.volume_cents,
                },
                PAYLOAD_EXECUTION_EVENT,
            )
            for deal in reversed(self._deals_since_locked(target.opened_at)):
                if deal.position_id == position_id and deal.is_close:
                    return deal
            raise TransportTimeoutError(f"position {position_id} closed but closing deal missing")
