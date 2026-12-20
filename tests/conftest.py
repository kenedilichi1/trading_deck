"""Suite-wide guard: no test may change the owner's config/risk.yaml or leave backups of it."""

import hashlib
from collections.abc import Iterator

import pytest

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
