"""Pluggable AlertSink adapters: NullAlertSink and Telegram Bot API adapter."""

import os

import httpx

from desk.intelligence.domain.shock import ShockAlert

TELEGRAM_API_BASE = "https://api.telegram.org"


class TelegramDeliveryError(RuntimeError):
    """Sanitized Telegram delivery failure (never contains the bot token)."""


class NullAlertSink:
    """No-op AlertSink for tests, replays, and unconfigured environments."""

    def send(self, alert: ShockAlert) -> None:
        del alert

    def send_text(self, message: str) -> None:
        del message


def format_shock_alert_text(alert: ShockAlert) -> str:
    """Format a ShockAlert as a clean plain-text message without secrets."""
    level_label = alert.level.upper()
    ts = alert.triggered_at.strftime("%Y-%m-%d %H:%M:%S UTC")
    lines = [f"[{level_label} SHOCK] {alert.currency} at {ts}"]
    for reason in alert.reasons:
        lines.append(f"- {reason}")
    return "\n".join(lines)


class TelegramAlertSink:
    """Dispatches formatted shock alerts via the Telegram Bot API."""

    def __init__(
        self,
        *,
        bot_token: str,
        chat_id: str,
        client: httpx.Client | None = None,
        timeout_seconds: float = 10.0,
    ) -> None:
        token = bot_token.strip()
        chat = chat_id.strip()
        if not token or not chat:
            raise ValueError("bot_token and chat_id must be non-empty")
        self._bot_token = token
        self._chat_id = chat
        self._client = client
        self._timeout = timeout_seconds

    @classmethod
    def from_env(cls) -> "TelegramAlertSink | None":
        """Build a TelegramAlertSink from TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID, or None."""
        token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
        chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
        if not token or not chat_id:
            return None
        return cls(bot_token=token, chat_id=chat_id)

    def send(self, alert: ShockAlert) -> None:
        self._post(format_shock_alert_text(alert), "shock alert")

    def send_text(self, message: str) -> None:
        self._post(message, "message")

    def _post(self, text: str, what: str) -> None:
        url = f"{TELEGRAM_API_BASE}/bot{self._bot_token}/sendMessage"
        payload = {"chat_id": self._chat_id, "text": text}
        try:
            if self._client is not None:
                response = self._client.post(url, json=payload, timeout=self._timeout)
                response.raise_for_status()
                return
            with httpx.Client() as client:
                response = client.post(url, json=payload, timeout=self._timeout)
                response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code
            raise TelegramDeliveryError(
                f"Telegram API returned HTTP {status} while sending {what}"
            ) from None
        except httpx.HTTPError as exc:
            raise TelegramDeliveryError(
                f"Telegram delivery failed ({type(exc).__name__})"
            ) from None
