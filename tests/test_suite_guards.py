"""The suite-wide guards in conftest.py: no test may read the owner's real .env or broker keys.

Assertions name keys only, never values, so a failure can't print a secret."""

import os

from desk.entrypoints.api.routes import crypto as crypto_routes
from desk.entrypoints.runners import env as env_module
from desk.shared.infrastructure.paths import REPO_ROOT

_CREDENTIAL_PREFIXES = ("GATE_", "CTRADER_", "TELEGRAM_")


def _credential_keys(values: dict[str, str]) -> list[str]:
    return sorted(k for k in values if k.startswith(_CREDENTIAL_PREFIXES))


def test_the_real_dotenv_reads_as_empty_in_tests() -> None:
    real = REPO_ROOT / ".env"
    assert _credential_keys(env_module.read_dotenv(real)) == []
    # Modules that imported the function by name are guarded too.
    assert _credential_keys(vars(crypto_routes)["read_dotenv"](real)) == []


def test_broker_credentials_are_not_in_the_test_environment() -> None:
    assert _credential_keys(dict(os.environ)) == []


def test_a_test_env_file_is_still_read(tmp_path) -> None:  # type: ignore[no-untyped-def]
    env = tmp_path / ".env"
    env.write_text("GATE_TESTNET_API_KEY=test-key\n", encoding="utf-8")
    assert env_module.read_dotenv(env)["GATE_TESTNET_API_KEY"] == "test-key"
