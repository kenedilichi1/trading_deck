"""The process environment plus a .env file, for the commands that talk to the broker."""

import os
from pathlib import Path


def read_dotenv(path: Path) -> dict[str, str]:
    """The process environment, filled in from `path` where a key is missing or empty."""
    merged = dict(os.environ)
    if not path.is_file():
        return merged
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, value = stripped.split("=", 1)
        k = key.strip()
        v = value.strip().strip('"').strip("'")
        if k and not merged.get(k):
            merged[k] = v
    return merged


def scrub_credentials(text: str, *secrets: str) -> str:
    """Replace every non-empty secret string in `text` with `[REDACTED]`."""
    scrubbed = text
    for secret in sorted((s for s in secrets if s), key=len, reverse=True):
        scrubbed = scrubbed.replace(secret, "[REDACTED]")
    return scrubbed
