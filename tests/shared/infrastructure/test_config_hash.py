"""Tests for deterministic config snapshot hashing."""

from pathlib import Path

from desk.shared.infrastructure.config_hash import config_snapshot_hashes, sha256_file


def test_sha256_file_is_deterministic_and_handles_missing(tmp_path: Path) -> None:
    missing = tmp_path / "nope.yaml"
    assert sha256_file(missing) is None

    target = tmp_path / "strategy.yaml"
    target.write_text("name: demo\n")
    first = sha256_file(target)
    second = sha256_file(target)
    assert first is not None and len(first) == 64
    assert first == second

    target.write_text("name: changed\n")
    assert sha256_file(target) != first


def test_config_snapshot_hashes_skips_missing_files(tmp_path: Path) -> None:
    a = tmp_path / "a.yaml"
    a.write_text("a: 1\n")
    b = tmp_path / "missing.yaml"
    hashes = config_snapshot_hashes({"a": a, "b": b})
    assert list(hashes) == ["a"]
    assert len(hashes["a"]) == 64
