"""Alert text rules and the status of the alert channel (pure)."""

import re
from typing import Final

from desk.shared.domain.record import Record
from desk.shared.domain.time import UtcDatetime

MAX_ALERT_CHARS: Final = 500
REDACTED: Final = "[REDACTED]"
_TELEGRAM_TOKEN: Final = re.compile(r"\b\d{6,}:[A-Za-z0-9_-]{20,}\b")
_KEY_LIKE: Final = re.compile(r"\b[A-Za-z0-9_-]{32,}\b")


class AlertStatus(Record):
    configured: bool
    channel: str | None
    last_sent_at: UtcDatetime | None = None
    last_error: str | None = None


def _redact_key_like(match: re.Match[str]) -> str:
    word = match.group(0)
    # a long mixed letters-and-digits run looks like a key; a plain long name does not
    has_digit = any(c.isdigit() for c in word)
    has_alpha = any(c.isalpha() for c in word)
    return REDACTED if has_digit and has_alpha else word


def scrub_alert_text(text: str, secrets: tuple[str, ...]) -> str:
    """Remove every known secret and anything shaped like a bot token or an API key, then cut the
    message to a short length. An alert is a few plain words, never a dump."""
    scrubbed = text
    for secret in sorted((s for s in secrets if s), key=len, reverse=True):
        scrubbed = scrubbed.replace(secret, REDACTED)
    scrubbed = _TELEGRAM_TOKEN.sub(REDACTED, scrubbed)
    scrubbed = _KEY_LIKE.sub(_redact_key_like, scrubbed)
    return scrubbed[:MAX_ALERT_CHARS]
