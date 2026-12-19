import importlib
from pathlib import Path

import pytest

from desk.shared.infrastructure import paths


def test_repo_root_defaults_to_the_checkout() -> None:
    assert (paths.REPO_ROOT / "config" / "risk.yaml").is_file()


def test_desk_root_env_overrides_repo_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DESK_ROOT", str(tmp_path))
    try:
        assert tmp_path == importlib.reload(paths).REPO_ROOT
    finally:
        monkeypatch.delenv("DESK_ROOT")
        importlib.reload(paths)
