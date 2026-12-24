"""Discover cTrader `ctidTraderAccountId` values using Spotware's JSON-over-SSL endpoint.

Uses stdlib `ssl` + `socket` on port 5036 with 4-byte big-endian length-prefixed JSON frames
so no extra runtime dependencies are needed. Host is chosen strictly from `account_mode`.
"""

import json
import socket
import ssl
import struct
from dataclasses import dataclass
from typing import Any, Final

from desk.trading.infrastructure.ctrader.config import AccountMode, resolve_host

JSON_PORT: Final[int] = 5036
PAYLOAD_APP_AUTH_REQ: Final[int] = 2100
PAYLOAD_APP_AUTH_RES: Final[int] = 2101
PAYLOAD_GET_ACCOUNTS_REQ: Final[int] = 2149
PAYLOAD_GET_ACCOUNTS_RES: Final[int] = 2150
PAYLOAD_OA_ERROR_RES: Final[int] = 2142
PAYLOAD_HEARTBEAT: Final[int] = 51
MAX_FRAME_BYTES: Final[int] = 4 * 1024 * 1024


class AccountDiscoveryError(RuntimeError):
    """Raised when fetching cTrader accounts fails."""


@dataclass(frozen=True)
class DiscoveredAccount:
    ctid_trader_account_id: int
    is_live: bool
    trader_login: int | None = None
    broker_title: str = ""


def _send_frame(sock: ssl.SSLSocket, message: dict[str, Any]) -> None:
    body = json.dumps(message).encode("utf-8")
    sock.sendall(body)


def _recv_exact(sock: ssl.SSLSocket, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise AccountDiscoveryError("cTrader connection closed unexpectedly")
        buf.extend(chunk)
    return bytes(buf)


def _recv_json_object(sock: ssl.SSLSocket, prefix: bytes) -> dict[str, Any]:
    buf = bytearray(prefix)
    decoder = json.JSONDecoder()
    while len(buf) <= MAX_FRAME_BYTES:
        text = buf.decode("utf-8", errors="ignore")
        try:
            obj, _ = decoder.raw_decode(text.lstrip())
        except json.JSONDecodeError:
            chunk = sock.recv(4096)
            if not chunk:
                raise AccountDiscoveryError(
                    f"cTrader closed connection mid-JSON: {text[:120]!r}"
                ) from None
            buf.extend(chunk)
            continue
        if not isinstance(obj, dict):
            raise AccountDiscoveryError("expected JSON object from cTrader")
        return obj
    raise AccountDiscoveryError("JSON response from cTrader exceeded max size")


def _recv_frame(sock: ssl.SSLSocket) -> dict[str, Any]:
    while True:
        header = _recv_exact(sock, 4)
        # Some cTrader JSON endpoints reply with raw unframed JSON (starts with `{`).
        if header.lstrip()[:1] == b"{":
            data = _recv_json_object(sock, header)
        else:
            (length,) = struct.unpack(">I", header)
            if length <= 0 or length > MAX_FRAME_BYTES:
                raise AccountDiscoveryError(
                    f"invalid frame length from cTrader: {length} (head={header!r})"
                )
            raw = _recv_exact(sock, length)
            data = json.loads(raw.decode("utf-8"))
            if not isinstance(data, dict):
                raise AccountDiscoveryError("expected JSON object from cTrader")
        if data.get("payloadType") == PAYLOAD_HEARTBEAT:
            continue
        return data


def _raise_if_error(msg: dict[str, Any]) -> None:
    if msg.get("payloadType") == PAYLOAD_OA_ERROR_RES:
        payload = msg.get("payload", {})
        code = payload.get("errorCode", "UNKNOWN") if isinstance(payload, dict) else "UNKNOWN"
        desc = payload.get("description", "") if isinstance(payload, dict) else ""
        raise AccountDiscoveryError(f"cTrader error ({code}): {desc}".strip())


def parse_accounts_response(message: dict[str, Any]) -> tuple[DiscoveredAccount, ...]:
    """Parse a `ProtoOAGetAccountListByAccessTokenRes` (2150) JSON envelope."""
    _raise_if_error(message)
    if message.get("payloadType") != PAYLOAD_GET_ACCOUNTS_RES:
        raise AccountDiscoveryError(
            f"unexpected payloadType {message.get('payloadType')} (expected 2150)"
        )
    payload = message.get("payload", {})
    raw_accounts = payload.get("ctidTraderAccount", []) if isinstance(payload, dict) else []
    found: list[DiscoveredAccount] = []
    for item in raw_accounts:
        if not isinstance(item, dict) or "ctidTraderAccountId" not in item:
            continue
        login = item.get("traderLogin")
        found.append(
            DiscoveredAccount(
                ctid_trader_account_id=int(item["ctidTraderAccountId"]),
                is_live=bool(item.get("isLive", False)),
                trader_login=int(login) if login is not None else None,
                broker_title=str(item.get("brokerTitleShort") or ""),
            )
        )
    return tuple(found)


def fetch_account_list(
    *,
    account_mode: AccountMode,
    client_id: str,
    client_secret: str,
    access_token: str,
    timeout_seconds: float = 15.0,
) -> tuple[DiscoveredAccount, ...]:
    """Connect to the cTrader JSON-over-SSL proxy and return all accounts for `access_token`."""
    host, _ = resolve_host(account_mode)
    ctx = ssl.create_default_context()
    try:
        with (
            socket.create_connection((host, JSON_PORT), timeout=timeout_seconds) as raw_sock,
            ctx.wrap_socket(raw_sock, server_hostname=host) as sock,
        ):
            sock.settimeout(timeout_seconds)
            _send_frame(
                sock,
                {
                    "clientMsgId": "app-auth-1",
                    "payloadType": PAYLOAD_APP_AUTH_REQ,
                    "payload": {
                        "clientId": client_id,
                        "clientSecret": client_secret,
                    },
                },
            )
            auth_res = _recv_frame(sock)
            _raise_if_error(auth_res)
            if auth_res.get("payloadType") != PAYLOAD_APP_AUTH_RES:
                raise AccountDiscoveryError(
                    f"unexpected auth payloadType {auth_res.get('payloadType')}"
                )
            _send_frame(
                sock,
                {
                    "clientMsgId": "get-accounts-1",
                    "payloadType": PAYLOAD_GET_ACCOUNTS_REQ,
                    "payload": {"accessToken": access_token},
                },
            )
            accounts_res = _recv_frame(sock)
            return parse_accounts_response(accounts_res)
    except OSError as e:
        raise AccountDiscoveryError(f"failed to reach {host}:{JSON_PORT}: {e}") from e
