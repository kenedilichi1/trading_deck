"""A Gate.io testnet broker built from the keys in `.env` (read-only callers)."""

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from desk.entrypoints.runners.env import read_dotenv, scrub_credentials
from desk.trading.infrastructure.gateio_broker import GateBroker, GateCredentials

MISSING_KEYS_WARNING = (
    "Gate.io testnet keys are missing: add GATE_TESTNET_API_KEY and GATE_TESTNET_API_SECRET "
    "to .env (see Crypto -> Risk preflight)."
)


@dataclass(frozen=True)
class GateTestnetConnection:
    """`broker` is None when it cannot be built; `warning` then says why. `secrets` are the
    credential strings to scrub from any error text before it is shown."""

    broker: GateBroker | None
    warning: str | None
    secrets: tuple[str, ...] = ()

    def scrub(self, text: str) -> str:
        return scrub_credentials(text, *self.secrets)


def gate_testnet_broker_from_env(
    env_path: Path,
    factory: Callable[[GateCredentials], GateBroker] | None,
    *,
    timeout: float = 10.0,
) -> GateTestnetConnection:
    """Build the testnet broker from `.env`, or say why not. A broker that reports live mode is
    refused."""
    env = read_dotenv(env_path)
    api_key = env.get("GATE_TESTNET_API_KEY", "").strip()
    api_secret = env.get("GATE_TESTNET_API_SECRET", "").strip()
    if not api_key or not api_secret:
        return GateTestnetConnection(broker=None, warning=MISSING_KEYS_WARNING)
    creds = GateCredentials(api_key=api_key, api_secret=api_secret)
    broker = (
        factory(creds)
        if factory is not None
        else GateBroker(account_mode="testnet", credentials=creds, timeout=timeout)
    )
    secrets = (api_secret, api_key)
    if broker.account_mode == "live":
        return GateTestnetConnection(
            broker=None,
            warning="Exchange close history was not fetched (the broker is in live mode).",
            secrets=secrets,
        )
    return GateTestnetConnection(broker=broker, warning=None, secrets=secrets)
