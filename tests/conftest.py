"""Suite-wide guards: no test may change the owner's config/risk.yaml or leave backups of it, and
no test may read the owner's real .env or broker credentials from the shell environment."""

import hashlib
import os
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

from desk.entrypoints.runners import env as env_module
from desk.risk.infrastructure.policy_file import RISK_POLICY_PATH
from desk.shared.infrastructure.paths import REPO_ROOT


def _fingerprint() -> tuple[str, list[str]]:
    digest = hashlib.sha256(RISK_POLICY_PATH.read_bytes()).hexdigest()
    backups = REPO_ROOT / "config" / "backups"
    return digest, sorted(p.name for p in backups.glob("*")) if backups.exists() else []


@pytest.fixture(scope="session", autouse=True)
def real_risk_file_is_untouched() -> Iterator[None]:
    before = _fingerprint()
    yield
    assert _fingerprint() == before, "a test changed config/risk.yaml or wrote to config/backups"


_REAL_DOTENV = (REPO_ROOT / ".env").resolve()
_CREDENTIAL_PREFIXES = ("GATE_", "CTRADER_", "TELEGRAM_")
_read_dotenv = env_module.read_dotenv


def _guarded_read_dotenv(path: Path) -> dict[str, str]:
    """The owner's real .env reads as empty in tests; a test's own .env file still works."""
    if Path(path).resolve() == _REAL_DOTENV:
        return {}
    return _read_dotenv(path)


@pytest.fixture(autouse=True)
def no_real_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    """Tests never see the owner's broker keys, so no test can reach a real exchange account."""
    for key in [k for k in os.environ if k.startswith(_CREDENTIAL_PREFIXES)]:
        monkeypatch.delenv(key)
    for name, module in list(sys.modules.items()):
        if name.startswith("desk.") and getattr(module, "read_dotenv", None) is _read_dotenv:
            monkeypatch.setattr(module, "read_dotenv", _guarded_read_dotenv)
