"""Builds the owner-alert notifier: Telegram when it is set up in the env file, else nothing."""

from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from desk.entrypoints.runners.env import read_dotenv
from desk.intelligence.application.ports import TextAlertSink
from desk.intelligence.infrastructure.alerts import TelegramAlertSink
from desk.operations.application.notifier import AlertNotifier

_SECRET_KEYS = ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID")
_SECRET_PREFIXES = ("GATE_", "CTRADER_")


def build_notifier(
    *,
    sink: TextAlertSink | None,
    env_path: Path,
    clock: Callable[[], datetime],
    background: bool = True,
) -> AlertNotifier:
    """`sink` wins when given (tests). Otherwise Telegram is used only when both
    TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID are set in the environment or the env file. Every
    broker and Telegram secret is removed from any alert text."""
    env = read_dotenv(env_path)
    secrets = tuple(
        value.strip()
        for key, value in env.items()
        if value.strip() and (key in _SECRET_KEYS or key.startswith(_SECRET_PREFIXES))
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
    return AlertNotifier(sink, channel=channel, clock=clock, secrets=secrets, background=background)
