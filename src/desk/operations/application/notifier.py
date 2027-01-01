"""Owner alerts for desk events (halts, pauses, data holds, the kill switch).

An alert is a courtesy and never a dependency: `notify` returns at once (the delivery runs on a
worker thread when `background` is set), swallows and logs every delivery error, and keeps the
error text in the status with secrets removed. The same message is never sent twice in a row.
Without a sink (no Telegram set up) nothing is sent."""

import logging
import queue
import threading
import time
from collections.abc import Callable
from datetime import datetime, timedelta

from desk.intelligence.application.ports import TextAlertSink
from desk.operations.domain.alerting import AlertStatus, scrub_alert_text

log = logging.getLogger(__name__)
REPEAT_WINDOW = timedelta(minutes=10)  # the same text inside this window is sent once
TEST_MESSAGE = "Desk alert test: alerts are set up and reaching you."


class AlertNotifier:
    def __init__(
        self,
        sink: TextAlertSink | None,
        *,
        channel: str | None,
        clock: Callable[[], datetime],
        secrets: tuple[str, ...] = (),
        background: bool = True,
        initial_error: str | None = None,
    ) -> None:
        self._sink = sink
        self._channel = channel if sink is not None else None
        self._clock = clock
        self._secrets = secrets
        self._lock = threading.Lock()
        self._last_message: str | None = None  # last accepted (pending or sent) message
        self._last_sent_at: datetime | None = None
        self._last_error: str | None = initial_error
        self._last_message_at: datetime | None = None
        self._queue: queue.Queue[str | None] = queue.Queue()
        self._worker: threading.Thread | None = None
        self._background = background and sink is not None

    def notify(self, message: str) -> None:
        """Send `message` unless it is blank, a repeat of the last one, or nothing is set up."""
        try:
            if self._sink is None:
                return
            text = scrub_alert_text(message, self._secrets).strip()
            if not text:
                return
            with self._lock:
                now = self._clock()
                if (
                    text == self._last_message
                    and self._last_message_at is not None
                    and now - self._last_message_at < REPEAT_WINDOW
                ):
                    return
                self._last_message = text
                self._last_message_at = now
            if self._background:
                self._start_worker()
                self._queue.put(text)
            else:
                self._deliver(text)
        except Exception:  # an alert must never break the caller
            log.exception("alert could not be queued")

    def reset_repeat_guard(self) -> None:
        """Forget the last message, so the next alert goes out even if it repeats it."""
        with self._lock:
            self._last_message = None
            self._last_message_at = None

    def send_test(self) -> AlertStatus:
        """Owner-triggered: send one test message now (repeats allowed) and report the status."""
        if self._sink is not None:
            self._deliver(TEST_MESSAGE, remember=False)
        return self.status()

    def status(self) -> AlertStatus:
        with self._lock:
            return AlertStatus(
                configured=self._sink is not None,
                channel=self._channel,
                last_sent_at=self._last_sent_at,
                last_error=self._last_error,
            )

    def flush(self, timeout: float = 2.0) -> None:
        """Wait (up to `timeout`) until every queued message has been handed to the sink."""
        deadline = time.monotonic() + timeout
        while self._queue.unfinished_tasks and time.monotonic() < deadline:
            time.sleep(0.005)

    def close(self) -> None:
        worker = self._worker
        if worker is not None:
            self._queue.put(None)
            worker.join(timeout=2.0)

    def _start_worker(self) -> None:
        with self._lock:
            if self._worker is None:
                self._worker = threading.Thread(target=self._work, name="desk-alerts", daemon=True)
                self._worker.start()

    def _work(self) -> None:
        while (text := self._queue.get()) is not None:
            try:
                self._deliver(text)
            finally:
                self._queue.task_done()
        self._queue.task_done()

    def _deliver(self, text: str, *, remember: bool = True) -> None:
        sink = self._sink
        if sink is None:
            return
        try:
            sink.send_text(text)
        except Exception as exc:
            error = scrub_alert_text(f"{type(exc).__name__}: {exc}", self._secrets)
            log.warning("alert delivery failed: %s", error)
            with self._lock:
                self._last_error = error
                if remember and self._last_message == text:
                    self._last_message = None  # a failed send may be tried again
            return
        with self._lock:
            self._last_sent_at = self._clock()
            self._last_error = None
