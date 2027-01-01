"""Gate.io API v4 authenticated broker adapter (testnet by default) and dry-run wrapper.

Safety invariants:
- Testnet by default (`account_mode="testnet"`); `account_mode` and `base_url` are immutable.
- API key hygiene: fails closed (`GatePermissionError`) on HTTP/auth error, malformed payload,
  missing `"permissions"` scopes, read-only key, or any withdrawal/transfer permission.
- Mandatory stop-loss on every order (`CryptoOrderRequest` + exchange trigger order, Rule 5).
  Uses single-position mode (`close=True, reduce_only=True`). If the exchange stop-loss trigger
  order fails after entry, immediately attempts a reduce-only market close and reports rollback
  status loudly in `GateOrderRejected`.
- Base-asset quantities are converted to/from Gate.io integer contracts via `quanto_multiplier`.
- Kill switch checked before every order submission (Rule 8) against BOTH `runtime/KILL_CRYPTO`
  and `runtime/KILL` via fail-closed `os.lstat`.
- Secrets are never included in `repr()`, `str()`, or error messages.
"""

import hashlib
import hmac
import json
import os
from collections.abc import Callable, Mapping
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
from desk.trading.application.crypto_ports import (
    CryptoAccountMode,
    CryptoAccountSnapshot,
    CryptoApiPermissions,
    CryptoCategory,
    CryptoOpenPosition,
    CryptoOrderOutcomeUnknownError,
    CryptoOrderRequest,
    CryptoOrderResult,
    CryptoUnprotectedPositionError,
    EmergencyCloseReport,
)
from desk.trading.domain.position_close import PositionClose, PositionCloseFetch

__all__ = [
    "DEFAULT_GATE_QUANTO_MULTIPLIERS",
    "MAINNET_BASE_URL",
    "TESTNET_BASE_URL",
    "CryptoAccountMode",
    "CryptoAccountSnapshot",
    "CryptoApiPermissions",
    "CryptoCategory",
    "CryptoOpenPosition",
    "CryptoOrderRequest",
    "CryptoOrderResult",
    "DryRunGateBroker",
    "EmergencyCloseReport",
    "GateBroker",
    "GateBrokerError",
    "GateCredentials",
    "GateOrderRejected",
    "GatePermissionError",
    "GateUnprotectedPositionError",
    "HttpRequest",
    "sign_gate_v4",
]

MAINNET_BASE_URL: Final = "https://api.gateio.ws/api/v4"
TESTNET_BASE_URL: Final = "https://api-testnet.gateapi.io/api/v4"
_API_PREFIX: Final = "/api/v4"
_EPOCH_UTC: Final = datetime(1970, 1, 1, tzinfo=UTC)
DEFAULT_GATE_QUANTO_MULTIPLIERS: Final[dict[str, Decimal]] = {
    "BTC_USDT": Decimal("0.0001"),
    "ETH_USDT": Decimal("0.01"),
    "SOL_USDT": Decimal("1"),
}
_DEFAULT_LINEAR_CONTRACTS: Final[tuple[str, ...]] = ("BTC_USDT", "ETH_USDT", "SOL_USDT")
_FORBIDDEN_PERMISSION_TOKENS: Final[tuple[str, ...]] = (
    "withdraw",
    "transfer",
    "accounttransfer",
    "submembertransfer",
)

HttpRequest = Callable[
    [str, str, dict[str, str], dict[str, Any] | None],
    Any,
]


_PRICE_PNL_REL_TOLERANCE = Decimal("0.10")
_PRICE_PNL_ABS_TOLERANCE = Decimal("0.01")


def _price_mapping_suspect(
    side: Side, entry: Decimal, exit_: Decimal, qty: Decimal, price_pnl: Decimal | None
) -> bool:
    """True when Gate's own price pnl disagrees with the pnl the mapped prices imply (wrong
    sign, or off by more than the tolerance), which would mean long and short price are swapped."""
    if price_pnl is None:
        return False
    expected = side.sign * (exit_ - entry) * qty
    tolerance = max(abs(expected) * _PRICE_PNL_REL_TOLERANCE, _PRICE_PNL_ABS_TOLERANCE)
    return abs(price_pnl - expected) > tolerance


class GateBrokerError(RuntimeError):
    """Base error for Gate.io broker communication or payload failures."""


class GateTransportError(GateBrokerError):
    """A request whose outcome is unknown: timeout, connection loss, 5xx or an unreadable reply.
    A write that fails this way may still have been applied by the exchange."""


class GatePermissionError(GateBrokerError):
    """Raised when API key verification fails or unsafe permissions are detected."""


class GateOrderRejected(GateBrokerError):
    """Raised when an order is blocked by safety rules or rejected by Gate.io."""


class GateOrderOutcomeUnknown(GateBrokerError, CryptoOrderOutcomeUnknownError):
    """Raised when an entry order may have filled but the reply was lost or unreadable.
    Deliberately not a GateOrderRejected: nothing may treat it as a clean rejection."""


class GateUnprotectedPositionError(GateOrderRejected, CryptoUnprotectedPositionError):
    """Raised when an entry order filled without a stop-loss and rollback close failed."""


class GateCredentials(Record):
    """Immutable Gate.io API credentials; `api_secret` is excluded from `repr()` and `str()`."""

    api_key: str = Field(min_length=1)
    api_secret: str = Field(min_length=1, repr=False)

    @model_validator(mode="after")
    def _validate_non_blank(self) -> Self:
        if not self.api_key.strip():
            raise ValueError("api_key must not be empty or whitespace")
        if not self.api_secret.strip():
            raise ValueError("api_secret must not be empty or whitespace")
        return self


def sign_gate_v4(
    *,
    api_secret: str,
    method: str,
    path: str,
    query_string: str,
    body: str,
    timestamp: str,
) -> str:
    """Compute Gate.io v4 HMAC-SHA512 hex signature."""
    body_hash = hashlib.sha512(body.encode("utf-8")).hexdigest()
    prehash = f"{method.upper()}\n{path}\n{query_string}\n{body_hash}\n{timestamp}"
    return hmac.new(
        api_secret.encode("utf-8"),
        prehash.encode("utf-8"),
        hashlib.sha512,
    ).hexdigest()


def _to_epoch_sec_str(dt: datetime) -> str:
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise ValueError(f"clock must return timezone-aware UTC datetime, got naive {dt!r}")
    return str((dt.astimezone(UTC) - _EPOCH_UTC) // timedelta(seconds=1))


def _parse_decimal(raw: Any, field_name: str) -> Decimal:
    if isinstance(raw, bool):
        raise GateBrokerError(f"invalid boolean decimal for {field_name}: {raw!r}")
    try:
        value = Decimal(str(raw))
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise GateBrokerError(f"invalid decimal for {field_name}: {raw!r}") from exc
    if not value.is_finite():
        raise GateBrokerError(f"non-finite decimal for {field_name}: {raw!r}")
    return value


def _to_gate_contract(symbol: str) -> str:
    instrument = CRYPTO_INSTRUMENTS.get(symbol)
    if instrument is not None:
        return f"{instrument.base}_{instrument.quote}"
    if "_" in symbol:
        return symbol
    if symbol.endswith("USDT") and len(symbol) > 4:
        return f"{symbol[:-4]}_USDT"
    raise GateBrokerError(f"cannot map symbol {symbol!r} to Gate.io contract")


def _from_gate_contract(contract: str) -> str:
    return contract.replace("_", "")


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
    ) -> Any:
        try:
            if method == "GET":
                response = httpx.get(url, params=data, headers=headers, timeout=timeout)
            elif method == "POST":
                body = json.dumps(data or {}, separators=(",", ":")).encode("utf-8")
                response = httpx.post(url, content=body, headers=headers, timeout=timeout)
            elif method == "DELETE":
                response = httpx.delete(url, params=data, headers=headers, timeout=timeout)
            else:
                raise GateBrokerError(f"unsupported HTTP method {method!r}")
            if response.is_error:
                detail = response.text.strip()[:300]
                error_cls = (
                    GateTransportError
                    if response.status_code >= 500 or response.status_code == 408
                    else GateBrokerError
                )
                raise error_cls(f"Gate.io HTTP {response.status_code} for {method} {url}: {detail}")
            return response.json()
        except GateBrokerError:
            raise
        except (httpx.HTTPError, ValueError) as exc:
            raise GateTransportError(
                f"Gate.io HTTP request failed for {method} {url}: {exc}"
            ) from exc

    return _request


def _validate_account_permissions(
    payload: Any, *, allow_unscoped_testnet: bool = False
) -> CryptoApiPermissions:
    if not isinstance(payload, dict):
        raise GatePermissionError("/futures/usdt/accounts: payload must be a JSON object")
    if "label" in payload:
        label = payload.get("label")
        message = payload.get("message", "unknown error")
        raise GatePermissionError(f"/futures/usdt/accounts: Gate.io error {label} ({message})")
    if not any(k in payload for k in ("user", "currency", "total")):
        raise GatePermissionError("/futures/usdt/accounts: malformed account payload")

    read_only_raw = payload.get("read_only", payload.get("readOnly", False))
    if bool(read_only_raw):
        raise GatePermissionError("/futures/usdt/accounts: API key is read-only and cannot trade")

    perms_raw = payload.get("permissions")
    if perms_raw is None and allow_unscoped_testnet:
        # Gate.io testnet /futures/usdt/accounts returns balance fields only (no real-fund
        # withdrawals exist on testnet). Live mode still fails closed without explicit scopes.
        return CryptoApiPermissions(
            read_only=False,
            has_contract_trade=True,
            has_spot_trade=False,
            has_withdrawal_or_transfer=False,
            raw_permissions={},
        )
    if not isinstance(perms_raw, dict):
        raise GatePermissionError(
            "/futures/usdt/accounts: API key permission scopes missing from exchange response"
        )

    normalized: dict[str, list[str]] = {}
    has_withdrawal_or_transfer = False
    has_spot_trade = False

    for category_key, entries in perms_raw.items():
        if not isinstance(category_key, str) or not isinstance(entries, list):
            raise GatePermissionError("/futures/usdt/accounts: malformed permissions object")
        str_entries: list[str] = []
        for entry in entries:
            if not isinstance(entry, str):
                raise GatePermissionError("/futures/usdt/accounts: malformed permission item")
            stripped = entry.strip()
            if not stripped:
                continue
            str_entries.append(stripped)
            lowered = stripped.lower()
            if any(tok in lowered for tok in _FORBIDDEN_PERMISSION_TOKENS):
                has_withdrawal_or_transfer = True
        normalized[category_key] = str_entries
        key_lower = category_key.lower()
        if key_lower == "wallet" and str_entries:
            has_withdrawal_or_transfer = True
        elif key_lower == "spot" and str_entries:
            has_spot_trade = True

    if has_withdrawal_or_transfer:
        raise GatePermissionError(
            "/futures/usdt/accounts: API key has forbidden withdrawal/transfer permissions"
        )

    return CryptoApiPermissions(
        read_only=False,
        has_contract_trade=True,
        has_spot_trade=has_spot_trade,
        has_withdrawal_or_transfer=False,
        raw_permissions=normalized,
    )


def _raise_if_gate_error(payload: Any, context: str) -> None:
    if isinstance(payload, dict) and "label" in payload:
        label = payload.get("label")
        message = payload.get("message", "unknown error")
        raise GateBrokerError(f"{context}: Gate.io error {label} ({message})")


def _extract_stop_trigger_order_ids(payload: Any, contract: str) -> list[str]:
    """Return string IDs of open reduce-only/close trigger orders for `contract`."""
    if not isinstance(payload, list):
        raise GateBrokerError("/futures/usdt/price_orders: payload must be a JSON list")

    ids: list[str] = []
    for item in payload:
        if not isinstance(item, dict):
            raise GateBrokerError(f"/futures/usdt/price_orders: malformed order entry {item!r}")
        initial = item.get("initial")
        trigger = item.get("trigger")
        if not isinstance(initial, dict) or not isinstance(trigger, dict):
            continue
        if not (initial.get("reduce_only") or initial.get("close")):
            continue
        if initial.get("contract") != contract:
            continue
        raw_id = item.get("id")
        if raw_id is not None and str(raw_id).strip():
            ids.append(str(raw_id).strip())
    return ids


def _extract_stop_trigger_prices(payload: Any, contract: str) -> list[Decimal]:
    """Return all positive stop prices from active stop trigger orders for `contract`."""
    if not isinstance(payload, list):
        raise GateBrokerError("/futures/usdt/price_orders: payload must be a JSON list")

    prices: list[Decimal] = []
    for item in payload:
        if not isinstance(item, dict):
            raise GateBrokerError(f"/futures/usdt/price_orders: malformed order entry {item!r}")
        initial = item.get("initial")
        trigger = item.get("trigger")
        if not isinstance(initial, dict) or not isinstance(trigger, dict):
            continue
        if not (initial.get("reduce_only") or initial.get("close")):
            continue
        if initial.get("contract") != contract:
            continue
        raw_price = trigger.get("price")
        if raw_price in ("", None):
            continue
        price = _parse_decimal(raw_price, "trigger.price")
        if price > 0:
            prices.append(price)
    return prices


def _loss_side_stop(side: Side, entry: Decimal, prices: list[Decimal]) -> Decimal | None:
    """The trigger on the position's losing side (the tightest, nearest the entry). With none on
    that side the first trigger is returned as is, so the wrong-side check downstream fails
    closed."""
    if not prices:
        return None
    loss_side = [p for p in prices if side.sign * (entry - p) > 0]
    if not loss_side:
        return prices[0]
    return max(loss_side) if side is Side.BUY else min(loss_side)


def _rollback_problem(resp: Any) -> str | None:
    """Why a reduce-only close reply does not prove the position is closed, else None."""
    if not isinstance(resp, dict):
        return f"unreadable reply {resp!r}"
    if "label" in resp:
        return f"rejected {resp!r}"
    raw_id = resp.get("id")
    if raw_id is None or not str(raw_id).strip():
        return f"no order id in {resp!r}"
    try:
        left = Decimal(str(resp.get("left")))
    except InvalidOperation:
        return f"no 'left' in {resp!r}"
    if not left.is_finite() or left != 0:
        return f"left={resp.get('left')!r}, not fully closed"
    return None


def _extract_active_stop_losses(payload: Any) -> dict[str, list[Decimal]]:
    """Parse `GET /futures/usdt/price_orders?status=open` into contract -> every trigger price
    (take-profits included; the caller picks the one on the position's loss side)."""
    if not isinstance(payload, list):
        raise GateBrokerError("/futures/usdt/price_orders: payload must be a JSON list")

    stops: dict[str, list[Decimal]] = {}
    for item in payload:
        if not isinstance(item, dict):
            raise GateBrokerError(f"/futures/usdt/price_orders: malformed order entry {item!r}")
        initial = item.get("initial")
        trigger = item.get("trigger")
        if not isinstance(initial, dict) or not isinstance(trigger, dict):
            continue
        if not (initial.get("reduce_only") or initial.get("close")):
            continue
        contract = initial.get("contract")
        if not isinstance(contract, str) or not contract.strip():
            continue
        raw_price = trigger.get("price")
        if raw_price in ("", None):
            continue
        price = _parse_decimal(raw_price, "trigger.price")
        if price > 0:
            stops.setdefault(contract, []).append(price)
    return stops


class GateBroker:
    """Gate.io API v4 authenticated broker adapter (testnet by default)."""

    def __init__(
        self,
        *,
        account_mode: CryptoAccountMode = "testnet",
        credentials: GateCredentials,
        http_request: HttpRequest | None = None,
        kill_switch_check: Callable[[], bool] | None = None,
        clock: Callable[[], datetime] | None = None,
        timeout: float = 15.0,
        quanto_multipliers: Mapping[str, Decimal] | None = None,
    ) -> None:
        if account_mode not in ("testnet", "live"):
            raise ValueError(f"account_mode must be 'testnet' or 'live', got {account_mode!r}")
        if timeout <= 0:
            raise ValueError(f"timeout must be positive, got {timeout}")

        resolved_quanto = dict(
            quanto_multipliers
            if quanto_multipliers is not None
            else DEFAULT_GATE_QUANTO_MULTIPLIERS
        )
        for contract, mult in resolved_quanto.items():
            if not mult.is_finite() or mult <= 0:
                raise ValueError(
                    f"quanto_multiplier for {contract!r} must be finite and > 0, got {mult}"
                )

        self._account_mode: CryptoAccountMode = account_mode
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
        self._quanto_multipliers: dict[str, Decimal] = resolved_quanto
        self._verified_permissions: CryptoApiPermissions | None = None

    @property
    def account_mode(self) -> CryptoAccountMode:
        return self._account_mode

    @property
    def base_url(self) -> str:
        return self._base_url

    def is_kill_switch_engaged(self) -> bool:
        return bool(self._kill_switch_check())

    def ensure_api_key_verified(self) -> CryptoApiPermissions:
        if self._verified_permissions is not None:
            return self._verified_permissions
        return self.verify_api_key()

    def _signed_request(
        self,
        method: Literal["GET", "POST", "DELETE"],
        endpoint: str,
        data: dict[str, Any] | None = None,
    ) -> Any:
        timestamp = _to_epoch_sec_str(self._clock())
        full_path = f"{_API_PREFIX}{endpoint}"
        if method in ("GET", "DELETE"):
            query_string = urlencode(data) if data else ""
            body_str = ""
        else:
            query_string = ""
            body_str = json.dumps(data or {}, separators=(",", ":"))

        signature = sign_gate_v4(
            api_secret=self._credentials.api_secret,
            method=method,
            path=full_path,
            query_string=query_string,
            body=body_str,
            timestamp=timestamp,
        )
        headers: dict[str, str] = {
            "KEY": self._credentials.api_key,
            "Timestamp": timestamp,
            "SIGN": signature,
            "Accept": "application/json",
        }
        if method == "POST":
            headers["Content-Type"] = "application/json"

        url = f"{self._base_url}{endpoint}"
        return self._http_request(method, url, headers, data)

    def verify_api_key(self) -> CryptoApiPermissions:
        """Query `GET /futures/usdt/accounts`, validate permissions, and cache verified state."""
        try:
            payload = self._signed_request("GET", "/futures/usdt/accounts")
        except GateBrokerError as exc:
            raise GatePermissionError(f"Gate.io API key verification failed: {exc}") from exc
        perms = _validate_account_permissions(
            payload, allow_unscoped_testnet=self._account_mode == "testnet"
        )
        self._verified_permissions = perms
        return perms

    def account_snapshot(self) -> CryptoAccountSnapshot:
        """Query `GET /futures/usdt/accounts` and parse balances, margins, and mode."""
        payload = self._signed_request("GET", "/futures/usdt/accounts")
        if not isinstance(payload, dict):
            raise GateBrokerError("/futures/usdt/accounts: payload must be a JSON object")
        if "label" in payload:
            label = payload.get("label")
            message = payload.get("message", "unknown error")
            raise GateBrokerError(f"/futures/usdt/accounts: Gate.io error {label} ({message})")
        if "total" not in payload or "available" not in payload:
            raise GateBrokerError(
                "/futures/usdt/accounts: malformed account payload (missing total/available)"
            )

        total = _parse_decimal(payload["total"], "total")
        available = _parse_decimal(payload["available"], "available")
        raw_upnl = payload.get("unrealised_pnl", "0")
        unrealised_pnl = (
            Decimal(0) if raw_upnl in ("", None) else _parse_decimal(raw_upnl, "unrealised_pnl")
        )
        raw_pos_margin = payload.get("position_margin", "0")
        position_margin = (
            Decimal(0)
            if raw_pos_margin in ("", None)
            else _parse_decimal(raw_pos_margin, "position_margin")
        )
        raw_order_margin = payload.get("order_margin", "0")
        order_margin = (
            Decimal(0)
            if raw_order_margin in ("", None)
            else _parse_decimal(raw_order_margin, "order_margin")
        )
        currency = str(payload.get("currency") or "USDT").strip().upper() or "USDT"
        in_dual_mode = bool(payload.get("in_dual_mode", False))
        return CryptoAccountSnapshot(
            currency=currency,
            total=total,
            available=available,
            unrealised_pnl=unrealised_pnl,
            equity=total + unrealised_pnl,
            position_margin=position_margin,
            order_margin=order_margin,
            in_dual_mode=in_dual_mode,
        )

    def open_positions(
        self,
        category: CryptoCategory = "linear",
    ) -> tuple[CryptoOpenPosition, ...]:
        """Fetch open futures positions and active stop-loss price orders in base units."""
        if category != "linear":
            return ()
        payload = self._signed_request("GET", "/futures/usdt/positions")
        if not isinstance(payload, list):
            raise GateBrokerError("/futures/usdt/positions: payload must be a JSON list")

        price_orders_payload = self._signed_request(
            "GET", "/futures/usdt/price_orders", {"status": "open"}
        )
        active_stops = _extract_active_stop_losses(price_orders_payload)

        positions: list[CryptoOpenPosition] = []
        for item in payload:
            if not isinstance(item, dict):
                raise GateBrokerError(f"/futures/usdt/positions: malformed position entry {item!r}")
            raw_size = item.get("size", 0)
            if raw_size in ("", None):
                continue
            signed_size = _parse_decimal(raw_size, "size")
            if signed_size == 0:
                continue

            raw_contract = item.get("contract")
            if not isinstance(raw_contract, str) or not raw_contract.strip():
                raise GateBrokerError("/futures/usdt/positions: missing or invalid 'contract'")

            quanto = self._quanto_multipliers.get(raw_contract, Decimal(1))
            side = Side.BUY if signed_size > 0 else Side.SELL
            qty = abs(signed_size) * quanto
            avg_price = _parse_decimal(item.get("entry_price", "0"), "entry_price")
            raw_pnl = item.get("unrealised_pnl", "0")
            unrealised_pnl = (
                Decimal(0) if raw_pnl in ("", None) else _parse_decimal(raw_pnl, "unrealised_pnl")
            )

            stop_loss: Decimal | None = _loss_side_stop(
                side, avg_price, active_stops.get(raw_contract, [])
            )
            if stop_loss is None:
                raw_sl = item.get("stop_loss", item.get("stop_loss_price"))
                if raw_sl not in ("", None):
                    parsed_sl = _parse_decimal(raw_sl, "stop_loss")
                    if parsed_sl > 0:
                        stop_loss = parsed_sl

            positions.append(
                CryptoOpenPosition(
                    symbol=_from_gate_contract(raw_contract),
                    side=side,
                    qty=qty,
                    avg_price=avg_price,
                    stop_loss=stop_loss,
                    unrealised_pnl=unrealised_pnl,
                )
            )
        return tuple(positions)

    def position_close_history(
        self, *, since: datetime | None = None, page_size: int = 100, max_pages: int = 10
    ) -> tuple[PositionClose, ...]:
        """Read-only: closed futures positions, newest first. See `fetch_position_close_history`
        for the per-row warnings this drops."""
        return self.fetch_position_close_history(
            since=since, page_size=page_size, max_pages=max_pages
        ).closes

    def fetch_position_close_history(
        self, *, since: datetime | None = None, page_size: int = 100, max_pages: int = 10
    ) -> PositionCloseFetch:
        """Read-only: closed futures positions, newest first (`GET /futures/usdt/position_close`).

        Rows for contracts this adapter has no quanto multiplier for are skipped silently (the
        desk never trades them). A malformed row, or one without `accum_size`, is skipped with a
        warning naming it; an error payload still raises `GateBrokerError`."""
        if page_size <= 0 or max_pages <= 0:
            raise ValueError("page_size and max_pages must be positive")
        closes: list[PositionClose] = []
        warnings: list[str] = []
        for page in range(max_pages):
            params: dict[str, Any] = {"limit": page_size, "offset": page * page_size}
            if since is not None:
                params["from"] = int(_to_epoch_sec_str(since))
            payload = self._signed_request("GET", "/futures/usdt/position_close", params)
            if not isinstance(payload, list):
                raise GateBrokerError("/futures/usdt/position_close: payload must be a JSON list")
            for item in payload:
                try:
                    parsed = self._parse_position_close(item)
                except GateBrokerError as exc:
                    label = item.get("contract") if isinstance(item, dict) else None
                    warnings.append(f"Gate position-close row for {label or '?'} skipped ({exc}).")
                    continue
                if parsed is not None:
                    closes.append(parsed)
            if len(payload) < page_size:
                break
        return PositionCloseFetch(closes=tuple(closes), warnings=tuple(warnings))

    def _parse_position_close(self, item: Any) -> PositionClose | None:
        if not isinstance(item, dict):
            raise GateBrokerError(f"/futures/usdt/position_close: malformed row {item!r}")
        contract = item.get("contract")
        if not isinstance(contract, str) or not contract:
            raise GateBrokerError("/futures/usdt/position_close: missing 'contract'")
        quanto = self._quanto_multipliers.get(contract)
        if quanto is None:
            return None
        side_raw = item.get("side")
        if side_raw not in ("long", "short"):
            raise GateBrokerError(f"{contract}: bad side {side_raw!r}")
        side = Side.BUY if side_raw == "long" else Side.SELL
        if item.get("accum_size") in ("", None):
            raise GateBrokerError(f"{contract}: no accum_size")
        contracts = abs(_parse_decimal(item.get("accum_size"), "accum_size"))
        if contracts == 0:
            raise GateBrokerError(f"{contract}: zero size")
        long_price = _parse_decimal(item.get("long_price"), "long_price")
        short_price = _parse_decimal(item.get("short_price"), "short_price")
        # A long is opened with a buy (long_price) and closed with a sell (short_price).
        entry, exit_ = (long_price, short_price) if side is Side.BUY else (short_price, long_price)

        def money(name: str) -> Decimal:
            raw = item.get(name)
            return Decimal(0) if raw in ("", None) else _parse_decimal(raw, name)

        price_pnl_raw = item.get("pnl_pnl")
        price_pnl = (
            None if price_pnl_raw in ("", None) else _parse_decimal(price_pnl_raw, "pnl_pnl")
        )
        qty = contracts * quanto
        opened_raw = item.get("first_open_time")
        try:
            closed_at = datetime.fromtimestamp(float(item["time"]), tz=UTC)
            opened_at = (
                datetime.fromtimestamp(float(opened_raw), tz=UTC)
                if opened_raw not in ("", None, 0)
                else None
            )
        except (KeyError, TypeError, ValueError, OverflowError) as exc:
            raise GateBrokerError(f"{contract}: bad time ({exc})") from exc
        try:
            return PositionClose(
                symbol=_from_gate_contract(contract),
                side=side,
                opened_at=opened_at,
                closed_at=closed_at,
                qty=qty,
                entry_price=entry,
                exit_price=exit_,
                pnl_usdt=money("pnl"),
                # Gate reports fees as negative pnl_fee; keep the sign so a rebate stays a rebate.
                fees_usdt=Decimal(0) - money("pnl_fee"),
                funding_usdt=money("pnl_fund"),
                text=str(item.get("text") or ""),
                price_pnl_usdt=price_pnl,
                price_mapping_suspect=_price_mapping_suspect(side, entry, exit_, qty, price_pnl),
            )
        except ValueError as exc:
            raise GateBrokerError(f"{contract}: invalid row ({exc})") from exc

    def place_market_order(
        self,
        request: CryptoOrderRequest,
        *,
        category: CryptoCategory | None = None,
    ) -> CryptoOrderResult:
        """Submit a market order and mandatory stop-loss trigger order (Rules 5 & 8)."""
        del category
        if self.is_kill_switch_engaged():
            raise GateOrderRejected("kill switch engaged")

        self.ensure_api_key_verified()

        contract = _to_gate_contract(request.symbol)
        quanto = self._quanto_multipliers.get(contract)
        if quanto is None:
            raise GateOrderRejected(f"missing quanto multiplier for contract {contract!r}")
        if request.qty % quanto != 0:
            raise GateOrderRejected(
                f"qty {request.qty} is not an exact multiple of quanto multiplier {quanto} "
                f"for {contract}"
            )
        contracts = int(request.qty // quanto)
        if contracts < 1:
            raise GateOrderRejected(
                f"qty {request.qty} converts to {contracts} contracts (< 1) for {contract}"
            )

        text = f"t-{request.client_order_id[:28]}"
        signed_contracts = contracts if request.side is Side.BUY else -contracts

        order_body: dict[str, Any] = {
            "contract": contract,
            "size": signed_contracts,
            "price": "0",
            "tif": "ioc",
            "text": text,
        }
        # A failure where the exchange may still have applied the order (timeout, transport
        # error, 5xx, unreadable reply) is NOT a rejection: the caller must check for a fill.
        try:
            order_resp = self._signed_request("POST", "/futures/usdt/orders", order_body)
        except GateTransportError as exc:
            raise GateOrderOutcomeUnknown(f"/futures/usdt/orders failed: {exc}") from exc
        except GateBrokerError as exc:
            raise GateOrderRejected(f"/futures/usdt/orders failed: {exc}") from exc
        except Exception as exc:
            raise GateOrderOutcomeUnknown(f"/futures/usdt/orders failed: {exc!r}") from exc

        if isinstance(order_resp, dict) and "label" in order_resp:
            raise GateOrderRejected(f"/futures/usdt/orders rejected: {order_resp!r}")
        if not isinstance(order_resp, dict):
            raise GateOrderOutcomeUnknown(f"/futures/usdt/orders: unreadable reply {order_resp!r}")
        raw_id = order_resp.get("id")
        if raw_id is None or not str(raw_id).strip():
            raise GateOrderOutcomeUnknown("/futures/usdt/orders: missing or empty 'id'")
        order_id = str(raw_id)

        # Rule 5: immediately submit mandatory exchange stop-loss trigger order (single-position).
        is_long = request.side is Side.BUY
        sl_body: dict[str, Any] = {
            "initial": {
                "contract": contract,
                "size": 0,
                "price": "0",
                "tif": "ioc",
                "close": True,
                "reduce_only": True,
                "text": text,
            },
            "trigger": {
                "strategy_type": 0,
                "price_type": 0,
                "price": str(request.stop_loss),
                "rule": 2 if is_long else 1,
            },
            "order_type": ("plan-close-long-position" if is_long else "plan-close-short-position"),
        }
        try:
            sl_resp = self._signed_request("POST", "/futures/usdt/price_orders", sl_body)
            if (
                not isinstance(sl_resp, dict)
                or "label" in sl_resp
                or sl_resp.get("id") is None
                or not str(sl_resp.get("id")).strip()
            ):
                raise GateBrokerError(f"invalid price_orders response: {sl_resp!r}")
        except Exception as sl_exc:
            # Fail closed: immediately attempt reduce-only close and report rollback loudly.
            close_body: dict[str, Any] = {
                "contract": contract,
                "size": 0,
                "price": "0",
                "tif": "ioc",
                "close": True,
                "reduce_only": True,
            }
            rollback_succeeded = False
            rollback_status = "unverified"
            try:
                rb_resp = self._signed_request("POST", "/futures/usdt/orders", close_body)
                problem = _rollback_problem(rb_resp)
                if problem is None:
                    rollback_succeeded = True
                    rollback_status = "succeeded"
                else:
                    rollback_status = f"unverified ({problem})"
            except Exception as rb_exc:
                rollback_status = f"unverified (FAILED: {rb_exc})"
            err_msg = (
                f"mandatory stop-loss trigger order failed for {contract} "
                f"(entry order_id={order_id}): {sl_exc}; rollback={rollback_status}"
            )
            if not rollback_succeeded:
                raise GateUnprotectedPositionError(err_msg) from sl_exc
            # The fill is confirmed and the close looks good: the caller must still re-check
            # that the net position is back to where it was.
            raise GateOrderOutcomeUnknown(err_msg) from sl_exc

        return CryptoOrderResult(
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
        category: CryptoCategory = "linear",
    ) -> EmergencyCloseReport:
        """Cancel all open orders and trigger orders per contract, then close every position."""
        closed_positions: list[str] = []
        errors: list[str] = []

        positions: tuple[CryptoOpenPosition, ...] = ()
        positions_loaded = False
        try:
            positions = self.open_positions(category)
            positions_loaded = True
        except Exception as exc:
            errors.append(f"open_positions failed: {exc}")

        target_contracts: list[str] = (
            list(_DEFAULT_LINEAR_CONTRACTS) if category == "linear" else []
        )
        for pos in positions:
            try:
                c = _to_gate_contract(pos.symbol)
                if c not in target_contracts:
                    target_contracts.append(c)
            except Exception as exc:
                errors.append(f"contract mapping for {pos.symbol} failed: {exc}")

        all_cancels_ok = bool(target_contracts)
        for contract in target_contracts:
            try:
                self._signed_request("DELETE", "/futures/usdt/orders", {"contract": contract})
            except Exception as exc:
                all_cancels_ok = False
                errors.append(f"cancel orders {contract} exception: {exc}")

        if not positions_loaded:
            return EmergencyCloseReport(
                cancelled_orders=all_cancels_ok,
                closed_positions=(),
                errors=tuple(errors),
            )

        open_contracts = {_to_gate_contract(pos.symbol) for pos in positions}
        closed_contracts: set[str] = set()
        for pos in positions:
            try:
                contract = _to_gate_contract(pos.symbol)
                close_body: dict[str, Any] = {
                    "contract": contract,
                    "size": 0,
                    "price": "0",
                    "tif": "ioc",
                    "close": True,
                    "reduce_only": True,
                }
                close_resp = self._signed_request("POST", "/futures/usdt/orders", close_body)
                if isinstance(close_resp, dict) and "label" in close_resp:
                    errors.append(f"close {pos.symbol} rejected: {close_resp!r}")
                else:
                    closed_positions.append(pos.symbol)
                    closed_contracts.add(contract)
            except Exception as exc:
                errors.append(f"close {pos.symbol} exception: {exc}")

        # Rule 5: cancel stop-loss price_orders ONLY for contracts that have no remaining
        # open position (already flat or successfully closed) so failed closes stay protected.
        for contract in target_contracts:
            if contract in open_contracts and contract not in closed_contracts:
                continue
            try:
                self._signed_request("DELETE", "/futures/usdt/price_orders", {"contract": contract})
            except Exception as exc:
                all_cancels_ok = False
                errors.append(f"cancel price_orders {contract} exception: {exc}")

        return EmergencyCloseReport(
            cancelled_orders=all_cancels_ok,
            closed_positions=tuple(closed_positions),
            errors=tuple(errors),
        )

    def close_position(self, symbol: str) -> bool:
        """Close `symbol` via reduce-only IOC market order, then clean up stop trigger orders.

        Safety invariants (Rules 5 & 8):
        - Deliberately allowed even when the kill switch is engaged because closing a position
          is strictly risk-reducing.
        - Cancels resting limit orders first, submits the market close BEFORE deleting
          `/futures/usdt/price_orders`, so if the close fails the exchange stop-loss stays intact.
        """
        self.ensure_api_key_verified()
        contract = _to_gate_contract(symbol)

        cancel_orders_resp = self._signed_request(
            "DELETE", "/futures/usdt/orders", {"contract": contract}
        )
        _raise_if_gate_error(cancel_orders_resp, f"cancel orders {contract}")

        close_body: dict[str, Any] = {
            "contract": contract,
            "size": 0,
            "price": "0",
            "tif": "ioc",
            "close": True,
            "reduce_only": True,
        }
        close_resp = self._signed_request("POST", "/futures/usdt/orders", close_body)
        _raise_if_gate_error(close_resp, f"close position {contract}")

        cancel_price_resp = self._signed_request(
            "DELETE", "/futures/usdt/price_orders", {"contract": contract}
        )
        _raise_if_gate_error(cancel_price_resp, f"cancel price_orders {contract}")
        return True

    def update_stop_loss(
        self,
        symbol: str,
        *,
        side: Side,
        new_stop: Decimal,
    ) -> Decimal:
        """Tighten an open position's exchange stop-loss trigger order (NEW before cancelling OLD).

        Safety invariants (Rules 4, 5, 8):
        - Refuses when kill switch is engaged.
        - Refuses non-finite or non-positive `new_stop`.
        - Strictly refuses widening or keeping the tightest active stop-loss across all open
          trigger orders for the contract.
        - Places the NEW tighter stop-loss trigger order BEFORE cancelling old trigger orders so
          the position is never left unprotected even if the new order fails.
        """
        if self.is_kill_switch_engaged():
            raise GateOrderRejected("kill switch engaged")
        if not new_stop.is_finite() or new_stop <= 0:
            raise GateOrderRejected(f"new_stop must be finite and positive, got {new_stop!r}")

        self.ensure_api_key_verified()
        contract = _to_gate_contract(symbol)
        normalized_symbol = _from_gate_contract(contract)

        positions = self.open_positions("linear")
        matched = next(
            (pos for pos in positions if pos.symbol == normalized_symbol and pos.side is side),
            None,
        )
        if matched is None:
            raise GateOrderRejected(f"no open {side.value} position found for {symbol}")

        price_orders_payload = self._signed_request(
            "GET", "/futures/usdt/price_orders", {"status": "open"}
        )
        old_ids = _extract_stop_trigger_order_ids(price_orders_payload, contract)
        active_prices = _extract_stop_trigger_prices(price_orders_payload, contract)
        if matched.stop_loss is not None:
            active_prices.append(matched.stop_loss)

        if active_prices:
            if side is Side.BUY:
                tightest = max(active_prices)
                if new_stop <= tightest:
                    raise GateOrderRejected("refusing to widen or keep existing long stop-loss")
            else:
                tightest = min(active_prices)
                if new_stop >= tightest:
                    raise GateOrderRejected("refusing to widen or keep existing short stop-loss")

        is_long = side is Side.BUY
        sl_body: dict[str, Any] = {
            "initial": {
                "contract": contract,
                "size": 0,
                "price": "0",
                "tif": "ioc",
                "close": True,
                "reduce_only": True,
            },
            "trigger": {
                "strategy_type": 0,
                "price_type": 0,
                "price": str(new_stop),
                "rule": 2 if is_long else 1,
            },
            "order_type": ("plan-close-long-position" if is_long else "plan-close-short-position"),
        }
        try:
            sl_resp = self._signed_request("POST", "/futures/usdt/price_orders", sl_body)
        except GateBrokerError as exc:
            raise GateOrderRejected(
                f"failed to submit tighter stop-loss for {contract}: {exc}"
            ) from exc

        if (
            not isinstance(sl_resp, dict)
            or "label" in sl_resp
            or sl_resp.get("id") is None
            or not str(sl_resp.get("id")).strip()
        ):
            raise GateOrderRejected(f"invalid price_orders response for {contract}: {sl_resp!r}")

        new_id = str(sl_resp["id"]).strip()

        # Best-effort cancel of superseded stop trigger orders AFTER the new tighter stop is live.
        for old_id in old_ids:
            if old_id == new_id:
                continue
            try:
                self._signed_request("DELETE", f"/futures/usdt/price_orders/{old_id}")
            except Exception:
                continue

        return new_stop


class DryRunGateBroker:
    """Dry-run wrapper: runs all safety checks and records simulated orders with zero writes."""

    def __init__(
        self,
        inner: GateBroker | None = None,
        *,
        kill_switch_check: Callable[[], bool] | None = None,
    ) -> None:
        self._inner = inner
        self._kill_switch_check: Callable[[], bool] | None = (
            kill_switch_check
            if kill_switch_check is not None
            else (_default_kill_switch_check if inner is None else None)
        )
        self.recorded_orders: list[CryptoOrderResult] = []
        self.recorded_closes: list[str] = []
        self.recorded_stop_updates: list[tuple[str, Side, Decimal]] = []

    @property
    def account_mode(self) -> CryptoAccountMode:
        if self._inner is not None:
            return self._inner.account_mode
        return "testnet"

    def is_kill_switch_engaged(self) -> bool:
        if self._kill_switch_check is not None and self._kill_switch_check():
            return True
        return self._inner is not None and self._inner.is_kill_switch_engaged()

    def verify_api_key(self) -> CryptoApiPermissions:
        if self._inner is None:
            raise GateBrokerError("DryRunGateBroker has no inner broker to verify API key")
        return self._inner.verify_api_key()

    def account_snapshot(self) -> CryptoAccountSnapshot:
        if self._inner is not None:
            return self._inner.account_snapshot()
        return CryptoAccountSnapshot(
            currency="USDT",
            total=Decimal("10000"),
            available=Decimal("10000"),
            unrealised_pnl=Decimal("0"),
            equity=Decimal("10000"),
        )

    def open_positions(
        self,
        category: CryptoCategory = "linear",
    ) -> tuple[CryptoOpenPosition, ...]:
        if self._inner is None:
            return ()
        return self._inner.open_positions(category)

    def place_market_order(
        self,
        request: CryptoOrderRequest,
        *,
        category: CryptoCategory | None = None,
    ) -> CryptoOrderResult:
        del category
        if self.is_kill_switch_engaged():
            raise GateOrderRejected("kill switch engaged")
        if self._inner is not None:
            self._inner.ensure_api_key_verified()

        simulated = CryptoOrderResult(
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
        category: CryptoCategory = "linear",
    ) -> EmergencyCloseReport:
        del category
        return EmergencyCloseReport(
            cancelled_orders=False,
            closed_positions=(),
            errors=(),
        )

    def close_position(self, symbol: str) -> bool:
        """Record a simulated position close with zero exchange writes."""
        self.recorded_closes.append(symbol)
        return True

    def update_stop_loss(
        self,
        symbol: str,
        *,
        side: Side,
        new_stop: Decimal,
    ) -> Decimal:
        """Validate safety invariants and record a simulated stop tightening with zero writes."""
        if self.is_kill_switch_engaged():
            raise GateOrderRejected("kill switch engaged")
        if not new_stop.is_finite() or new_stop <= 0:
            raise GateOrderRejected(f"new_stop must be finite and positive, got {new_stop!r}")
        self.recorded_stop_updates.append((symbol, side, new_stop))
        return new_stop
