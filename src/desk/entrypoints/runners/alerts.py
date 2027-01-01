"""Builds the owner-alert notifier: Telegram when it is set up in the env file, else nothing."""

from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from desk.entrypoints.runners.env import read_dotenv
from desk.intelligence.application.ports import TextAlertSink
from desk.intelligence.infrastructure.alerts import TelegramAlertSink
from desk.operations.application.notifier import AlertNotifier

_MIN_SECRET_LENGTH = 8  # a shorter value is never scrubbed: it would mangle ordinary words
_SECRET_WORDS = ("SECRET", "TOKEN", "KEY")


def _is_secret_name(name: str) -> bool:
    """Real secrets only: the Telegram bot token, and Gate or cTrader keys, secrets and tokens.
    The Telegram chat id, cTrader account id, client id and redirect URI are not secrets."""
    if name == "TELEGRAM_BOT_TOKEN":
        return True
    return name.startswith(("GATE_", "CTRADER_")) and any(w in name for w in _SECRET_WORDS)


def build_notifier(
    *,
    sink: TextAlertSink | None,
    env_path: Path,
    clock: Callable[[], datetime],
    background: bool = True,
) -> AlertNotifier:
    """`sink` wins when given (tests). Otherwise Telegram is used only when both
    TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID are set in the environment or the env file. An
    unreadable env file never stops the app: the notifier comes up with no sink and says why in
    its status. The message names the error type only, never the file's content."""
    problem: str | None = None
    try:
        env = read_dotenv(env_path)
    except (OSError, ValueError) as exc:  # UnicodeDecodeError is a ValueError
        env = {}
        problem = f"alerts are off: the .env file could not be read ({type(exc).__name__})"
    secrets = tuple(
        value.strip()
        for key, value in env.items()
        if _is_secret_name(key) and len(value.strip()) >= _MIN_SECRET_LENGTH
    )
    channel: str | None = None
    if sink is not None:
        channel = "telegram"
    else:
        token = env.get("TELEGRAM_BOT_TOKEN", "").strip()
        chat = env.get("TELEGRAM_CHAT_ID", "").strip()
        if token and chat:
            sink = TelegramAlertSink(bot_token=token, chat_id=chat)
            channel = "telegram"
    return AlertNotifier(
        sink,
        channel=channel,
        clock=clock,
        secrets=secrets,
        background=background,
        initial_error=problem,
    )
