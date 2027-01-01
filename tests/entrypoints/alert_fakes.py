"""Fakes for the owner alerts: a notifier that records, one that breaks, and a fake sink."""


class RecordingNotifier:
    def __init__(self) -> None:
        self.messages: list[str] = []

    def notify(self, message: str) -> None:
        self.messages.append(message)


class BrokenNotifier:
    """Breaks the contract on purpose: callers must survive it."""

    def __init__(self) -> None:
        self.calls = 0

    def notify(self, message: str) -> None:
        self.calls += 1
        raise RuntimeError("the alert channel exploded")


class RecordingSink:
    def __init__(self, *, fail: bool = False) -> None:
        self.sent: list[str] = []
        self.fail = fail

    def send_text(self, message: str) -> None:
        if self.fail:
            raise RuntimeError("Telegram delivery failed (ConnectError)")
        self.sent.append(message)
