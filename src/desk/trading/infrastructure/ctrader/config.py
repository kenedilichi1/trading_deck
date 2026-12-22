"""cTrader Open API configuration and strict demo/live host separation (Rule 6)."""

from collections.abc import Mapping
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict, Field

CTRADER_DEMO_HOST: Final[str] = "demo.ctraderapi.com"
CTRADER_LIVE_HOST: Final[str] = "live.ctraderapi.com"
CTRADER_PORT: Final[int] = 5035
DEFAULT_REDIRECT_URI: Final[str] = "http://127.0.0.1:8765/callback"

AccountMode = Literal["demo", "live"]


class CTraderConfigError(ValueError):
    """Raised when required cTrader environment configuration is missing or invalid."""


class AccountModeMismatchError(RuntimeError):
    """Raised when the broker account's live/demo flag disagrees with RiskPolicy.account_mode."""


def resolve_host(account_mode: AccountMode) -> tuple[str, int]:
    """Select the cTrader proxy endpoint purely from RiskPolicy.account_mode."""
    if account_mode == "demo":
        return (CTRADER_DEMO_HOST, CTRADER_PORT)
    if account_mode == "live":
        return (CTRADER_LIVE_HOST, CTRADER_PORT)
    raise CTraderConfigError(f"unsupported account_mode: {account_mode!r}")


class CTraderConfig(BaseModel):
    """Validated cTrader credentials. Secrets are never rendered in repr()."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    account_mode: AccountMode
    client_id: str = Field(min_length=1)
    client_secret: str = Field(min_length=1, repr=False)
    access_token: str = Field(min_length=1, repr=False)
    refresh_token: str = Field(min_length=1, repr=False)
    account_id: int = Field(gt=0)
    redirect_uri: str = DEFAULT_REDIRECT_URI

    @property
    def host(self) -> str:
        return resolve_host(self.account_mode)[0]

    @property
    def port(self) -> int:
        return resolve_host(self.account_mode)[1]


def _require(env: Mapping[str, str], key: str) -> str:
    value = env.get(key, "").strip()
    if not value:
        raise CTraderConfigError(f"missing required environment variable: {key}")
    return value


def load_ctrader_config(env: Mapping[str, str], *, account_mode: AccountMode) -> CTraderConfig:
    """Load cTrader credentials from environment variables; fail closed if any are missing."""
    raw_account_id = _require(env, "CTRADER_ACCOUNT_ID")
    try:
        account_id = int(raw_account_id)
    except ValueError as e:
        raise CTraderConfigError(
            f"CTRADER_ACCOUNT_ID must be an integer: {raw_account_id!r}"
        ) from e
    if account_id <= 0:
        raise CTraderConfigError(f"CTRADER_ACCOUNT_ID must be positive: {account_id}")
    redirect_uri = env.get("CTRADER_REDIRECT_URI", DEFAULT_REDIRECT_URI).strip()
    return CTraderConfig(
        account_mode=account_mode,
        client_id=_require(env, "CTRADER_CLIENT_ID"),
        client_secret=_require(env, "CTRADER_CLIENT_SECRET"),
        access_token=_require(env, "CTRADER_ACCESS_TOKEN"),
        refresh_token=_require(env, "CTRADER_REFRESH_TOKEN"),
        account_id=account_id,
        redirect_uri=redirect_uri or DEFAULT_REDIRECT_URI,
    )
