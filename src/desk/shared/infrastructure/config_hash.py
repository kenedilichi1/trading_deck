"""Deterministic SHA-256 config file hashing for reproducible journal snapshots."""

import hashlib
from collections.abc import Mapping
from pathlib import Path


def sha256_file(path: Path) -> str | None:
    """Return the lowercase hex SHA-256 digest of a file, or None if it does not exist."""
    if not path.is_file():
        return None
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def config_snapshot_hashes(paths: Mapping[str, Path]) -> dict[str, str]:
    """Hash each named config file that exists on disk."""
    out: dict[str, str] = {}
    for label, path in paths.items():
        value = sha256_file(path)
        if value is not None:
            out[label] = value
    return out
