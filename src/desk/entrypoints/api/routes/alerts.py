"""/api/alerts: whether owner alerts are set up, and the owner's test message."""

import threading
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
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


TEST_INTERVAL = timedelta(seconds=30)


def alerts_router(
    notifier: AlertNotifier, write: Callable[..., None], clock: Callable[[], datetime]
) -> APIRouter:
    router = APIRouter()
    last_test: list[datetime] = []
    lock = threading.Lock()

    @router.get("/api/alerts/status")
    def status() -> AlertStatusResponse:
        return _respond(notifier)

    @router.post("/api/alerts/test", dependencies=[Depends(write)])
    def send_test() -> AlertStatusResponse:
        """Owner-only: send one test message. Without Telegram nothing is sent."""
        with lock:
            now = clock()
            if last_test and now - last_test[0] < TEST_INTERVAL:
                raise HTTPException(
                    status_code=429,
                    detail="A test alert was just sent. Wait 30 seconds and try again.",
                )
            last_test[:] = [now]
        notifier.send_test()
        return _respond(notifier)

    return router
