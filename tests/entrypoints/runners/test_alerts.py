"""Building the owner-alert notifier from the env file: which values are secrets, and what
happens when the file is missing or unreadable."""

from datetime import UTC, datetime
from pathlib import Path

from desk.entrypoints.runners.alerts import build_notifier
from tests.entrypoints.alert_fakes import RecordingSink

NOW = datetime(2026, 3, 20, 12, 0, tzinfo=UTC)
TOKEN = "123456789:AAHdqTcvCH1vGWJxfSeofSAs0K5PALDsaw9"
ENV = f"""\
TELEGRAM_BOT_TOKEN={TOKEN}
TELEGRAM_CHAT_ID=987654321
GATE_TESTNET_API_KEY=gatekey-abcdef12
GATE_TESTNET_API_SECRET=gatesecret-98765zyx
CTRADER_CLIENT_ID=ctrader-client-id-1
CTRADER_CLIENT_SECRET=ctrader-secret-4321
CTRADER_ACCESS_TOKEN=ctrader-access-5566
CTRADER_REFRESH_TOKEN=ctrader-refresh-7788
CTRADER_ACCOUNT_ID=12345678
CTRADER_REDIRECT_URI=http://localhost:8080/callback
GATE_SHORT_SECRET=abc
"""


def notifier(tmp_path: Path, sink: RecordingSink | None = None, text: str = ENV):  # type: ignore[no-untyped-def]
    env = tmp_path / ".env"
    env.write_text(text, encoding="utf-8")
    return build_notifier(
        sink=sink or RecordingSink(), env_path=env, clock=lambda: NOW, background=False
    )


def sent_through(tmp_path: Path, message: str) -> str:
    sink = RecordingSink()
    notifier(tmp_path, sink).notify(message)
    return sink.sent[0]


def test_real_secrets_are_removed_from_an_alert(tmp_path: Path) -> None:
    secrets = [
        TOKEN,
        "gatekey-abcdef12",
        "gatesecret-98765zyx",
        "ctrader-secret-4321",
        "ctrader-access-5566",
        "ctrader-refresh-7788",
    ]
    out = sent_through(tmp_path, "failed: " + " ".join(secrets))
    for secret in secrets:
        assert secret not in out
    assert out.count("[REDACTED]") == len(secrets)


def test_the_chat_id_account_id_redirect_uri_and_short_values_are_not_treated_as_secrets(
    tmp_path: Path,
) -> None:
    message = (
        "chat 987654321 account 12345678 uri http://localhost:8080/callback abc ctrader-client-id-1"
    )
    assert sent_through(tmp_path, message) == message


def test_a_configured_env_file_makes_a_telegram_notifier(tmp_path: Path) -> None:
    env = tmp_path / ".env"
    env.write_text(ENV, encoding="utf-8")
    status = build_notifier(sink=None, env_path=env, clock=lambda: NOW).status()
    assert status.configured and status.channel == "telegram" and status.last_error is None


def test_a_missing_env_file_means_no_alerts_and_no_error(tmp_path: Path) -> None:
    status = build_notifier(sink=None, env_path=tmp_path / "nope.env", clock=lambda: NOW).status()
    assert not status.configured and status.last_error is None


def test_an_unreadable_env_file_never_stops_the_app_and_says_why(tmp_path: Path) -> None:
    env = tmp_path / ".env"
    env.write_bytes(b"TELEGRAM_BOT_TOKEN=\xff\xfe\x00broken\n")
    n = build_notifier(sink=None, env_path=env, clock=lambda: NOW)  # must not raise
    status = n.status()
    assert not status.configured and status.channel is None
    assert status.last_error is not None and "UnicodeDecodeError" in status.last_error
    n.notify("a halt")  # sends nothing, raises nothing


def test_an_env_path_that_is_a_directory_never_stops_the_app(tmp_path: Path) -> None:
    folder = tmp_path / "dir.env"
    folder.mkdir()
    status = build_notifier(sink=None, env_path=folder, clock=lambda: NOW).status()
    assert not status.configured
