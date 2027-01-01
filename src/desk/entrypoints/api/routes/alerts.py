"""/api/alerts: whether owner alerts are set up, and the owner's test message."""

from collections.abc import Callable
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from desk.operations.application.notifier import AlertNotifier


class AlertStatusResponse(BaseModel):
    configured: bool  # True when Telegram is set up (bot token and chat id in .env)
    channel: Literal["telegram"] | None
    last_sent_at: datetime | None
    last_error: str | None  # the last delivery problem, with secrets removed


def _respond(notifier: AlertNotifier) -> AlertStatusResponse:
    status = notifier.status()
    return AlertStatusResponse(
        configured=status.configured,
        channel="telegram" if status.channel == "telegram" else None,
        last_sent_at=status.last_sent_at,
        last_error=status.last_error,
    )


def alerts_router(notifier: AlertNotifier, write: Callable[..., None]) -> APIRouter:
    router = APIRouter()

    @router.get("/api/alerts/status")
    def status() -> AlertStatusResponse:
        return _respond(notifier)

    @router.post("/api/alerts/test", dependencies=[Depends(write)])
    def send_test() -> AlertStatusResponse:
        """Owner-only: send one test message. Without Telegram nothing is sent."""
        notifier.send_test()
        return _respond(notifier)

    return router
