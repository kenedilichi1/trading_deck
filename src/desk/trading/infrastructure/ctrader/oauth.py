"""cTrader Open API OAuth 2.0 helpers (authorization URL, token exchange, refresh, .env write)."""

import os
from pathlib import Path
from typing import Final
from urllib.parse import urlencode

import httpx
from pydantic import BaseModel, ConfigDict, Field

AUTHORIZE_URL: Final[str] = "https://id.ctrader.com/my/settings/openapi/grantingaccess/"
TOKEN_URL: Final[str] = "https://openapi.ctrader.com/apps/token"
DEFAULT_TIMEOUT_SECONDS: Final[float] = 15.0


class OAuthTokenSet(BaseModel):
    model_config = ConfigDict(frozen=True)

    access_token: str = Field(repr=False)
    refresh_token: str = Field(repr=False)
    expires_in: int


class OAuthError(RuntimeError):
    """Raised when cTrader OAuth token exchange or refresh fails."""


def build_authorize_url(
    *,
    client_id: str,
    redirect_uri: str,
    scope: str = "trading",
) -> str:
    query = urlencode(
        {
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "scope": scope,
            "product": "web",
        }
    )
    return f"{AUTHORIZE_URL}?{query}"


def _parse_token_response(response: httpx.Response) -> OAuthTokenSet:
    if response.status_code != 200:
        raise OAuthError(f"cTrader OAuth returned HTTP {response.status_code}")
    try:
        data = response.json()
    except ValueError as e:
        raise OAuthError("cTrader OAuth returned invalid JSON") from e
    if not isinstance(data, dict):
        raise OAuthError("cTrader OAuth response was not a JSON object")
    if data.get("errorCode") or data.get("error"):
        code = data.get("errorCode") or data.get("error")
        desc = data.get("description") or data.get("error_description") or ""
        raise OAuthError(f"cTrader OAuth error ({code}): {desc}".strip())
    if "accessToken" not in data or "refreshToken" not in data:
        keys = ", ".join(sorted(str(k) for k in data))
        raise OAuthError(f"cTrader OAuth response missing required token fields (got: {keys})")
    try:
        expires_in = int(data.get("expiresIn", 0))
    except (TypeError, ValueError) as e:
        raise OAuthError("cTrader OAuth returned invalid expiresIn") from e
    return OAuthTokenSet(
        access_token=str(data["accessToken"]),
        refresh_token=str(data["refreshToken"]),
        expires_in=expires_in,
    )


def _fetch_tokens(params: dict[str, str], client: httpx.Client | None) -> OAuthTokenSet:
    try:
        if client is not None:
            response = client.get(TOKEN_URL, params=params, timeout=DEFAULT_TIMEOUT_SECONDS)
        else:
            with httpx.Client(timeout=DEFAULT_TIMEOUT_SECONDS) as own_client:
                response = own_client.get(TOKEN_URL, params=params)
    except httpx.HTTPError as e:
        raise OAuthError(f"cTrader OAuth request failed: {e}") from e
    return _parse_token_response(response)


def exchange_code(
    *,
    client_id: str,
    client_secret: str,
    redirect_uri: str,
    code: str,
    client: httpx.Client | None = None,
) -> OAuthTokenSet:
    params = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": redirect_uri,
        "client_id": client_id,
        "client_secret": client_secret,
    }
    return _fetch_tokens(params, client)


def refresh_tokens(
    *,
    client_id: str,
    client_secret: str,
    refresh_token: str,
    client: httpx.Client | None = None,
) -> OAuthTokenSet:
    params = {
        "grant_type": "refresh_token",
        "refreshToken": refresh_token,
        "client_id": client_id,
        "client_secret": client_secret,
    }
    return _fetch_tokens(params, client)


def write_tokens_to_env(env_path: Path, *, access_token: str, refresh_token: str) -> None:
    """Atomically update CTRADER_ACCESS_TOKEN and CTRADER_REFRESH_TOKEN in a .env file."""
    updates = {
        "CTRADER_ACCESS_TOKEN": access_token,
        "CTRADER_REFRESH_TOKEN": refresh_token,
    }
    lines = env_path.read_text().splitlines() if env_path.exists() else []
    seen: set[str] = set()
    out: list[str] = []
    for line in lines:
        stripped = line.strip()
        if "=" in stripped and not stripped.startswith("#"):
            key = stripped.split("=", 1)[0].strip()
            if key in updates:
                out.append(f"{key}={updates[key]}")
                seen.add(key)
                continue
        out.append(line)
    for key, value in updates.items():
        if key not in seen:
            out.append(f"{key}={value}")
    tmp_path = env_path.with_suffix(".env.tmp")
    fd = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write("\n".join(out) + "\n")
            f.flush()
            os.fsync(f.fileno())
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise
    os.chmod(tmp_path, 0o600)
    tmp_path.replace(env_path)
