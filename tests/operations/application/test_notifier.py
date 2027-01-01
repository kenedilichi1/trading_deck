"""The alert notifier: delivery that never breaks the caller, and never repeats itself."""

import threading
from datetime import UTC, datetime, timedelta

from desk.operations.application.notifier import AlertNotifier

T0 = datetime(2026, 3, 20, 12, 0, tzinfo=UTC)


class FakeSink:
    def __init__(self, *, fail: bool = False) -> None:
        self.sent: list[str] = []
        self.fail = fail

    def send_text(self, message: str) -> None:
        if self.fail:
            raise RuntimeError("Telegram delivery failed (ConnectError) token=SECRETTOKEN1")
        self.sent.append(message)


class Clock:
    def __init__(self) -> None:
        self.now = T0

    def __call__(self) -> datetime:
        return self.now


def make(sink: FakeSink | None, clock: Clock | None = None, **kw: object) -> AlertNotifier:
    return AlertNotifier(
        sink,
        channel="telegram" if sink else None,
        clock=clock or Clock(),
        background=False,
        **kw,  # type: ignore[arg-type]
    )


def test_a_message_is_sent_once_and_the_status_records_when() -> None:
    sink, clock = FakeSink(), Clock()
    n = make(sink, clock)
    n.notify("Spot Paper autopilot halted: x")
    assert sink.sent == ["Spot Paper autopilot halted: x"]
    status = n.status()
    assert status.configured and status.channel == "telegram"
    assert status.last_sent_at == T0 and status.last_error is None


def test_the_same_message_twice_in_a_row_is_sent_once_but_a_repeat_after_another_is_sent() -> None:
    sink = FakeSink()
    n = make(sink)
    n.notify("a")
    n.notify("a")
    n.notify("b")
    n.notify("a")
    assert sink.sent == ["a", "b", "a"]


def test_nothing_is_sent_when_not_configured() -> None:
    n = make(None)
    n.notify("a")
    status = n.status()
    assert not status.configured and status.channel is None
    assert status.last_sent_at is None and status.last_error is None


def test_a_failing_sink_is_swallowed_logged_and_scrubbed_in_the_status() -> None:
    n = make(FakeSink(fail=True), secrets=("SECRETTOKEN1",))
    n.notify("a")  # must not raise
    status = n.status()
    assert status.last_sent_at is None
    assert status.last_error is not None
    assert "SECRETTOKEN1" not in status.last_error and "ConnectError" in status.last_error


def test_a_failed_send_can_be_retried_with_the_same_message() -> None:
    sink = FakeSink(fail=True)
    n = make(sink)
    n.notify("a")
    sink.fail = False
    n.notify("a")
    assert sink.sent == ["a"]
    assert n.status().last_error is None


def test_secrets_never_reach_the_sink() -> None:
    sink = FakeSink()
    make(sink, secrets=("hunter2-secret",)).notify("bad key hunter2-secret here")
    assert "hunter2-secret" not in sink.sent[0]


def test_a_blank_message_is_not_sent() -> None:
    sink = FakeSink()
    make(sink).notify("   ")
    assert sink.sent == []


def test_send_test_sends_even_a_repeat_and_reports_the_outcome() -> None:
    sink, clock = FakeSink(), Clock()
    n = make(sink, clock)
    n.send_test()
    clock.now += timedelta(minutes=1)
    status = n.send_test()
    assert len(sink.sent) == 2 and all("test" in m.lower() for m in sink.sent)
    assert status.last_sent_at == clock.now


def test_send_test_without_a_sink_sends_nothing() -> None:
    assert not make(None).send_test().configured


def test_a_slow_sink_does_not_block_the_caller_when_running_in_the_background() -> None:
    release, started = threading.Event(), threading.Event()

    class Slow:
        def send_text(self, message: str) -> None:
            started.set()
            release.wait(5)

    n = AlertNotifier(Slow(), channel="telegram", clock=Clock(), background=True)
    try:
        t = threading.Thread(target=lambda: n.notify("a"))
        t.start()
        t.join(1.0)
        assert not t.is_alive()  # notify returned while the sink was still busy
        assert started.wait(2)
    finally:
        release.set()
        n.close()


def test_the_same_message_within_ten_minutes_is_sent_once_and_after_eleven_twice() -> None:
    sink, clock = FakeSink(), Clock()
    n = make(sink, clock)
    n.notify("halted")
    clock.now += timedelta(minutes=9, seconds=59)
    n.notify("halted")
    assert sink.sent == ["halted"]
    clock.now += timedelta(minutes=1, seconds=1)  # 11 minutes after the first
    n.notify("halted")
    assert sink.sent == ["halted", "halted"]


def test_reset_repeat_guard_lets_the_same_message_through_at_once() -> None:
    sink = FakeSink()
    n = make(sink)
    n.notify("halted")
    n.reset_repeat_guard()
    n.notify("halted")
    assert sink.sent == ["halted", "halted"]


def test_a_startup_problem_shows_in_the_status_without_a_sink() -> None:
    n = AlertNotifier(None, channel=None, clock=Clock(), initial_error="alerts off: bad .env")
    assert n.status().last_error == "alerts off: bad .env" and not n.status().configured
