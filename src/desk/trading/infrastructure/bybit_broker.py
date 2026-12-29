"""Bybit V5 private REST broker adapter (testnet by default) and dry-run wrapper.

Safety invariants:
- Testnet by default (`account_mode="testnet"`); `account_mode` and `base_url` are immutable.
- API key hygiene: fails closed (`BybitPermissionError`) if read-only, if any withdrawal or
  transfer permission is enabled, or if neither ContractTrade nor Spot trade is enabled.
- Mandatory stop-loss on every order (`BybitOrderRequest` enforces Rule 5).
- Kill switch checked before every order submission (Rule 8).
- Secrets are never included in `repr()`, `str()`, or error messages.
"""

import hashlib
import hmac
import json
import os
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Final, Literal, Self
from urllib.parse import urlencode

import httpx
from pydantic import Field, model_validator

from desk.market_data.domain.instrument import CRYPTO_INSTRUMENTS
from desk.shared.domain.primitives import Side
from desk.shared.domain.record import Record
from desk.shared.infrastructure.paths import REPO_ROOT

MAINNET_BASE_URL: Final = "https://api.bybit.com"
TESTNET_BASE_URL: Final = "https://api-testnet.bybit.com"
_EPOCH_UTC: Final = datetime(1970, 1, 1, tzinfo=UTC)
_MAX_CLIENT_ORDER_ID_LEN: Final = 36
_FORBIDDEN_PERMISSION_TOKENS: Final[tuple[str, ...]] = (
    "withdraw",
    "transfer",
    "accounttransfer",
    "submembertransfer",
)

BybitAccountMode = Literal["testnet", "live"]
BybitCategory = Literal["linear", "spot"]
HttpRequest = Callable[
    [str, str, dict[str, str], dict[str, Any] | None],
    dict[str, Any],
]


class BybitBrokerError(RuntimeError):
    """Base error for Bybit broker communication or payload failures."""


class BybitPermissionError(BybitBrokerError):
    """Raised when API key permissions are missing, read-only, or allow withdrawals/transfers."""


class BybitOrderRejected(BybitBrokerError):
    """Raised when an order is blocked by safety rules or rejected by Bybit."""


class BybitCredentials(Record):
    """Immutable Bybit API credentials; `api_secret` is excluded from `repr()` and `str()`."""

    api_key: str = Field(min_length=1)
    api_secret: str = Field(min_length=1, repr=False)

    @model_validator(mode="after")
    def _validate_non_blank(self) -> Self:
        if not self.api_key.strip():
            raise ValueError("api_key must not be empty or whitespace")
        if not self.api_secret.strip():
            raise ValueError("api_secret must not be empty or whitespace")
        return self


def sign_bybit_v5(
    *,
    api_key: str,
    api_secret: str,
    timestamp_ms: int,
    recv_window: int,
    payload: str,
) -> str:
    """Compute Bybit V5 HMAC-SHA256 hex signature of timestamp+api_key+recv_window+payload."""
    prehash = f"{timestamp_ms}{api_key}{recv_window}{payload}"
    return hmac.new(
        api_secret.encode("utf-8"),
        prehash.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


class BybitApiPermissions(Record):
    read_only: bool
    has_contract_trade: bool
    has_spot_trade: bool
    has_withdrawal_or_transfer: bool
    raw_permissions: dict[str, list[str]]


def validate_api_permissions(payload: dict[str, Any]) -> BybitApiPermissions:
    """Parse `/v5/user/query-api` and fail closed on unsafe or insufficient permissions."""
    if not isinstance(payload, dict):
        raise BybitPermissionError("/v5/user/query-api: payload must be a JSON object")

    ret_code = payload.get("retCode")
    if type(ret_code) is not int or ret_code != 0:
        ret_msg = payload.get("retMsg", "unknown error")
        raise BybitPermissionError(f"/v5/user/query-api: Bybit retCode={ret_code} ({ret_msg})")

    result = payload.get("result")
    if not isinstance(result, dict):
        raise BybitPermissionError("/v5/user/query-api: missing or invalid 'result' object")

    read_only_raw = result.get("readOnly")
    if type(read_only_raw) is not int:
        raise BybitPermissionError("/v5/user/query-api: missing or invalid 'result.readOnly'")
    if read_only_raw != 0:
        raise BybitPermissionError("/v5/user/query-api: API key is read-only and cannot trade")

    perms_raw = result.get("permissions")
    if not isinstance(perms_raw, dict):
        raise BybitPermissionError("/v5/user/query-api: missing or invalid 'result.permissions'")

    normalized: dict[str, list[str]] = {}
    has_withdrawal_or_transfer = False
    has_contract_trade = False
    has_spot_trade = False

    for category_key, entries in perms_raw.items():
        if not isinstance(category_key, str) or not isinstance(entries, list):
            raise BybitPermissionError("/v5/user/query-api: malformed permission category entry")
        str_entries: list[str] = []
        for entry in entries:
            if not isinstance(entry, str):
                raise BybitPermissionError(
                    "/v5/user/query-api: malformed permission item (expected str)"
                )
            stripped = entry.strip()
            if not stripped:
                continue
            str_entries.append(stripped)
            lowered = stripped.lower()
            if any(token in lowered for token in _FORBIDDEN_PERMISSION_TOKENS):
                has_withdrawal_or_transfer = True

        normalized[category_key] = str_entries
        key_lower = category_key.lower()
        if key_lower == "wallet" and str_entries:
            has_withdrawal_or_transfer = True
        elif key_lower == "contracttrade" and str_entries:
            has_contract_trade = True
        elif key_lower == "spot" and str_entries:
            has_spot_trade = True

    if has_withdrawal_or_transfer:
        raise BybitPermissionError(
            "/v5/user/query-api: API key has forbidden withdrawal/transfer permissions"
        )

    if not has_contract_trade and not has_spot_trade:
        raise BybitPermissionError(
            "/v5/user/query-api: API key has neither ContractTrade nor Spot trade permissions"
        )

    return BybitApiPermissions(
        read_only=False,
        has_contract_trade=has_contract_trade,
        has_spot_trade=has_spot_trade,
        has_withdrawal_or_transfer=False,
        raw_permissions=normalized,
    )


class BybitOrderRequest(Record):
    client_order_id: str
    symbol: str
    side: Side
    qty: Decimal = Field(gt=0, allow_inf_nan=False)
    entry_price_hint: Decimal = Field(gt=0, allow_inf_nan=False)
    stop_loss: Decimal = Field(gt=0, allow_inf_nan=False)
    take_profit: Decimal | None = Field(default=None, gt=0, allow_inf_nan=False)

    @model_validator(mode="after")
    def _validate_order(self) -> Self:
        if not self.client_order_id.strip():
            raise ValueError("client_order_id must not be empty or whitespace")
        if len(self.client_order_id) > _MAX_CLIENT_ORDER_ID_LEN:
            raise ValueError(f"client_order_id exceeds max length {_MAX_CLIENT_ORDER_ID_LEN}")

        instrument = CRYPTO_INSTRUMENTS.get(self.symbol)
        if instrument is None:
            raise ValueError(f"unknown crypto instrument {self.symbol!r}")

        if not instrument.is_valid_qty(self.qty):
            raise ValueError(
                f"invalid qty {self.qty} for {self.symbol} "
                f"(min_qty={instrument.min_qty}, qty_step={instrument.qty_step})"
            )

        if self.side.sign * (self.entry_price_hint - self.stop_loss) <= 0:
            raise ValueError(
                f"stop_loss {self.stop_loss} is on the wrong side of "
                f"entry_price_hint {self.entry_price_hint} for {self.side.value}"
            )

        if (
            self.take_profit is not None
            and self.side.sign * (self.take_profit - self.entry_price_hint) <= 0
        ):
            raise ValueError(
                f"take_profit {self.take_profit} is on the wrong side of "
                f"entry_price_hint {self.entry_price_hint} for {self.side.value}"
            )

        return self


class BybitOrderResult(Record):
    order_id: str
    client_order_id: str
    symbol: str
    side: Side
    qty: Decimal
    stop_loss: Decimal
    dry_run: bool = False


class BybitOpenPosition(Record):
    symbol: str
    side: Side
    qty: Decimal
    avg_price: Decimal
    stop_loss: Decimal | None
    unrealised_pnl: Decimal


class EmergencyCloseReport(Record):
    cancelled_orders: bool
    closed_positions: tuple[str, ...]
    errors: tuple[str, ...]


def _to_epoch_ms(dt: datetime) -> int:
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise ValueError(f"clock must return timezone-aware UTC datetime, got naive {dt!r}")
    return (dt.astimezone(UTC) - _EPOCH_UTC) // timedelta(milliseconds=1)


def _side_to_bybit(side: Side) -> str:
    return "Buy" if side is Side.BUY else "Sell"


def _side_from_bybit(raw: Any) -> Side:
    if raw == "Buy":
        return Side.BUY
    if raw == "Sell":
        return Side.SELL
    raise BybitBrokerError(f"unexpected Bybit position side {raw!r}")


def _parse_decimal(raw: Any, field_name: str) -> Decimal:
    try:
        value = Decimal(str(raw))
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise BybitBrokerError(f"invalid decimal for {field_name}: {raw!r}") from exc
    if not value.is_finite():
        raise BybitBrokerError(f"non-finite decimal for {field_name}: {raw!r}")
    return value


def _flag_exists_fail_closed(path: Path) -> bool:
    """True if anything exists at `path` (even a dangling symlink) or if it cannot be checked."""
    try:
        os.lstat(path)
        return True
    except FileNotFoundError:
        return False
    except OSError:
        return True


def _default_kill_switch_check() -> bool:
    """Fail-closed default kill-switch check against runtime/KILL_CRYPTO and runtime/KILL."""
    runtime_dir = REPO_ROOT / "runtime"
    return _flag_exists_fail_closed(runtime_dir / "KILL_CRYPTO") or _flag_exists_fail_closed(
        runtime_dir / "KILL"
    )


def _default_http_request(timeout: float) -> HttpRequest:
    def _request(
        method: str,
        url: str,
        headers: dict[str, str],
        data: dict[str, Any] | None,
    ) -> dict[str, Any]:
        try:
            if method == "GET":
                response = httpx.get(url, params=data, headers=headers, timeout=timeout)
            elif method == "POST":
                body = json.dumps(data or {}, separators=(",", ":")).encode("utf-8")
                response = httpx.post(url, content=body, headers=headers, timeout=timeout)
            else:
                raise BybitBrokerError(f"unsupported HTTP method {method!r}")
            response.raise_for_status()
            parsed = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise BybitBrokerError(f"Bybit HTTP request failed for {method} {url}: {exc}") from exc
        if not isinstance(parsed, dict):
            raise BybitBrokerError(f"Bybit response for {method} {url} was not a JSON object")
        return parsed

    return _request


class BybitBroker:
    """Bybit V5 authenticated broker adapter (testnet by default)."""

    def __init__(
        self,
        *,
        account_mode: BybitAccountMode = "testnet",
        credentials: BybitCredentials,
        http_request: HttpRequest | None = None,
        kill_switch_check: Callable[[], bool] | None = None,
        clock: Callable[[], datetime] | None = None,
        recv_window: int = 5000,
        timeout: float = 15.0,
    ) -> None:
        if account_mode not in ("testnet", "live"):
            raise ValueError(f"account_mode must be 'testnet' or 'live', got {account_mode!r}")
        if recv_window <= 0:
            raise ValueError(f"recv_window must be positive, got {recv_window}")
        if timeout <= 0:
            raise ValueError(f"timeout must be positive, got {timeout}")

        self._account_mode: BybitAccountMode = account_mode
        self._base_url: str = TESTNET_BASE_URL if account_mode == "testnet" else MAINNET_BASE_URL
        self._credentials = credentials
        self._http_request: HttpRequest = (
            http_request if http_request is not None else _default_http_request(timeout)
        )
        self._kill_switch_check: Callable[[], bool] = (
            kill_switch_check if kill_switch_check is not None else _default_kill_switch_check
        )
        self._clock: Callable[[], datetime] = (
            clock if clock is not None else (lambda: datetime.now(tz=UTC))
        )
        self._recv_window = recv_window
        self._verified_permissions: BybitApiPermissions | None = None

    @property
    def account_mode(self) -> BybitAccountMode:
        return self._account_mode

    @property
    def base_url(self) -> str:
        return self._base_url

    def is_kill_switch_engaged(self) -> bool:
        return bool(self._kill_switch_check())

    def ensure_api_key_verified(self) -> BybitApiPermissions:
        if self._verified_permissions is not None:
            return self._verified_permissions
        return self.verify_api_key()

    def _signed_request(
        self,
        method: Literal["GET", "POST"],
        path: str,
        data: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        timestamp_ms = _to_epoch_ms(self._clock())
        if method == "GET":
            payload_str = urlencode(data) if data else ""
        else:
            payload_str = json.dumps(data or {}, separators=(",", ":"))

        signature = sign_bybit_v5(
            api_key=self._credentials.api_key,
            api_secret=self._credentials.api_secret,
            timestamp_ms=timestamp_ms,
            recv_window=self._recv_window,
            payload=payload_str,
        )
        headers: dict[str, str] = {
            "X-BAPI-API-KEY": self._credentials.api_key,
            "X-BAPI-TIMESTAMP": str(timestamp_ms),
            "X-BAPI-RECV-WINDOW": str(self._recv_window),
            "X-BAPI-SIGN": signature,
        }
        if method == "POST":
            headers["Content-Type"] = "application/json"

        url = f"{self._base_url}{path}"
        return self._http_request(method, url, headers, data)

    def verify_api_key(self) -> BybitApiPermissions:
        """Query `/v5/user/query-api`, validate permissions, and cache verified state."""
        payload = self._signed_request("GET", "/v5/user/query-api")
        perms = validate_api_permissions(payload)
        self._verified_permissions = perms
        return perms

    def open_positions(self, category: BybitCategory = "linear") -> tuple[BybitOpenPosition, ...]:
        """Fetch non-zero open positions from `/v5/position/list`."""
        params: dict[str, Any] = {"category": category}
        if category == "linear":
            params["settleCoin"] = "USDT"
        payload = self._signed_request("GET", "/v5/position/list", params)

        ret_code = payload.get("retCode")
        if type(ret_code) is not int or ret_code != 0:
            ret_msg = payload.get("retMsg", "unknown error")
            raise BybitBrokerError(f"/v5/position/list: Bybit retCode={ret_code} ({ret_msg})")

        result = payload.get("result")
        if not isinstance(result, dict) or not isinstance(result.get("list"), list):
            raise BybitBrokerError("/v5/position/list: missing or invalid 'result.list'")

        positions: list[BybitOpenPosition] = []
        for item in result["list"]:
            if not isinstance(item, dict):
                raise BybitBrokerError(f"/v5/position/list: malformed position entry {item!r}")
            raw_size = item.get("size", "0")
            if raw_size in ("", None):
                continue
            qty = _parse_decimal(raw_size, "size")
            if qty <= 0:
                continue

            raw_sl = item.get("stopLoss")
            stop_loss: Decimal | None = None
            if raw_sl not in ("", None):
                parsed_sl = _parse_decimal(raw_sl, "stopLoss")
                if parsed_sl > 0:
                    stop_loss = parsed_sl

            raw_pnl = item.get("unrealisedPnl", "0")
            unrealised_pnl = (
                Decimal(0) if raw_pnl in ("", None) else _parse_decimal(raw_pnl, "unrealisedPnl")
            )

            raw_symbol = item.get("symbol")
            if not isinstance(raw_symbol, str) or not raw_symbol.strip():
                raise BybitBrokerError("/v5/position/list: missing or invalid 'symbol'")

            positions.append(
                BybitOpenPosition(
                    symbol=raw_symbol,
                    side=_side_from_bybit(item.get("side")),
                    qty=qty,
                    avg_price=_parse_decimal(item.get("avgPrice", "0"), "avgPrice"),
                    stop_loss=stop_loss,
                    unrealised_pnl=unrealised_pnl,
                )
            )
        return tuple(positions)

    def place_market_order(
        self,
        request: BybitOrderRequest,
        *,
        category: BybitCategory | None = None,
    ) -> BybitOrderResult:
        """Submit a market order with mandatory stop-loss after kill-switch & API-key checks."""
        if self.is_kill_switch_engaged():
            raise BybitOrderRejected("kill switch engaged")

        perms = self.ensure_api_key_verified()

        instrument = CRYPTO_INSTRUMENTS[request.symbol]
        resolved_category: BybitCategory = (
            category
            if category is not None
            else ("spot" if instrument.market_kind == "crypto_spot" else "linear")
        )
        if resolved_category == "linear" and not perms.has_contract_trade:
            raise BybitPermissionError("API key lacks ContractTrade permission for linear orders")
        if resolved_category == "spot" and not perms.has_spot_trade:
            raise BybitPermissionError("API key lacks Spot permission for spot orders")

        wire_symbol = f"{instrument.base}{instrument.quote}"
        body: dict[str, Any] = {
            "category": resolved_category,
            "symbol": wire_symbol,
            "side": _side_to_bybit(request.side),
            "orderType": "Market",
            "qty": str(request.qty),
            "orderLinkId": request.client_order_id,
            "stopLoss": str(request.stop_loss),
        }
        if request.take_profit is not None:
            body["takeProfit"] = str(request.take_profit)

        payload = self._signed_request("POST", "/v5/order/create", body)
        ret_code = payload.get("retCode")
        if type(ret_code) is not int or ret_code != 0:
            ret_msg = payload.get("retMsg", "unknown error")
            raise BybitOrderRejected(f"/v5/order/create: Bybit retCode={ret_code} ({ret_msg})")

        result = payload.get("result")
        order_id = result.get("orderId") if isinstance(result, dict) else None
        if not isinstance(order_id, str) or not order_id.strip():
            raise BybitOrderRejected("/v5/order/create: missing or empty 'result.orderId'")

        return BybitOrderResult(
            order_id=order_id,
            client_order_id=request.client_order_id,
            symbol=request.symbol,
            side=request.side,
            qty=request.qty,
            stop_loss=request.stop_loss,
            dry_run=False,
        )

    def emergency_cancel_and_close_all(
        self,
        category: BybitCategory = "linear",
    ) -> EmergencyCloseReport:
        """Cancel all open orders and submit reduce-only market closes for all open positions."""
        cancelled_orders = False
        closed_positions: list[str] = []
        errors: list[str] = []

        cancel_body: dict[str, Any] = {"category": category}
        if category == "linear":
            cancel_body["settleCoin"] = "USDT"
        try:
            cancel_resp = self._signed_request("POST", "/v5/order/cancel-all", cancel_body)
            ret_code = cancel_resp.get("retCode")
            if type(ret_code) is int and ret_code == 0:
                cancelled_orders = True
            else:
                ret_msg = cancel_resp.get("retMsg", "unknown error")
                errors.append(f"cancel-all failed: retCode={ret_code} ({ret_msg})")
        except Exception as exc:
            errors.append(f"cancel-all exception: {exc}")

        try:
            positions = self.open_positions(category)
        except Exception as exc:
            errors.append(f"open_positions failed: {exc}")
            return EmergencyCloseReport(
                cancelled_orders=cancelled_orders,
                closed_positions=(),
                errors=tuple(errors),
            )

        for pos in positions:
            close_side = Side.SELL if pos.side is Side.BUY else Side.BUY
            close_body: dict[str, Any] = {
                "category": category,
                "symbol": pos.symbol,
                "side": _side_to_bybit(close_side),
                "orderType": "Market",
                "qty": str(pos.qty),
                "reduceOnly": True,
            }
            try:
                close_resp = self._signed_request("POST", "/v5/order/create", close_body)
                ret_code = close_resp.get("retCode")
                if type(ret_code) is int and ret_code == 0:
                    closed_positions.append(pos.symbol)
                else:
                    ret_msg = close_resp.get("retMsg", "unknown error")
                    errors.append(f"close {pos.symbol} failed: retCode={ret_code} ({ret_msg})")
            except Exception as exc:
                errors.append(f"close {pos.symbol} exception: {exc}")

        return EmergencyCloseReport(
            cancelled_orders=cancelled_orders,
            closed_positions=tuple(closed_positions),
            errors=tuple(errors),
        )


class DryRunBybitBroker:
    """Dry-run wrapper: runs all safety checks and records simulated orders with zero writes."""

    def __init__(
        self,
        inner: BybitBroker | None = None,
        *,
        kill_switch_check: Callable[[], bool] | None = None,
    ) -> None:
        self._inner = inner
        self._kill_switch_check = kill_switch_check
        self.recorded_orders: list[BybitOrderResult] = []

    def verify_api_key(self) -> BybitApiPermissions:
        if self._inner is None:
            raise BybitBrokerError("DryRunBybitBroker has no inner broker to verify API key")
        return self._inner.verify_api_key()

    def open_positions(self, category: BybitCategory = "linear") -> tuple[BybitOpenPosition, ...]:
        if self._inner is None:
            return ()
        return self._inner.open_positions(category)

    def place_market_order(
        self,
        request: BybitOrderRequest,
        *,
        category: BybitCategory | None = None,
    ) -> BybitOrderResult:
        del category
        if self._kill_switch_check is not None and self._kill_switch_check():
            raise BybitOrderRejected("kill switch engaged")
        if self._inner is not None and self._inner.is_kill_switch_engaged():
            raise BybitOrderRejected("kill switch engaged")
        if self._inner is not None:
            self._inner.ensure_api_key_verified()

        simulated = BybitOrderResult(
            order_id=f"dry-run-{len(self.recorded_orders) + 1}",
            client_order_id=request.client_order_id,
            symbol=request.symbol,
            side=request.side,
            qty=request.qty,
            stop_loss=request.stop_loss,
            dry_run=True,
        )
        self.recorded_orders.append(simulated)
        return simulated

    def emergency_cancel_and_close_all(
        self,
        category: BybitCategory = "linear",
    ) -> EmergencyCloseReport:
        del category
        return EmergencyCloseReport(
            cancelled_orders=False,
            closed_positions=(),
            errors=(),
        )
