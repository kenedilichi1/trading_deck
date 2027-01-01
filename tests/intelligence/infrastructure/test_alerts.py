import json
from datetime import UTC, datetime

import httpx
import pytest

from desk.intelligence.domain.shock import ShockAlert
from desk.intelligence.infrastructure.alerts import (
    NullAlertSink,
    TelegramAlertSink,
    format_shock_alert_text,
)

T0 = datetime(2026, 6, 15, 14, 0, tzinfo=UTC)


def _alert() -> ShockAlert:
    return ShockAlert(
        alert_id="alert-1",
        currency="USD",
        level="severe",
        reasons=("Unscheduled Fed emergency cut", "Abnormal move: 4.10x ATR (>= 3.50x)"),
        triggered_at=T0,
    )


def test_null_alert_sink_is_noop() -> None:
    NullAlertSink().send(_alert())


def test_format_shock_alert_text_includes_level_currency_time_and_reasons() -> None:
    text = format_shock_alert_text(_alert())
    assert "SEVERE" in text
    assert "USD" in text
    assert "2026-06-15" in text
    assert "Unscheduled Fed emergency cut" in text
    assert "Abnormal move: 4.10x ATR" in text


def test_telegram_from_env_returns_none_when_unconfigured(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("TELEGRAM_CHAT_ID", raising=False)
    assert TelegramAlertSink.from_env() is None

    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123456:SECRET_TOKEN")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "   ")
    assert TelegramAlertSink.from_env() is None

    monkeypatch.setenv("TELEGRAM_CHAT_ID", "987654321")
    sink = TelegramAlertSink.from_env()
    assert sink is not None


def test_telegram_alert_sink_posts_payload_via_mock_transport() -> None:
    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["method"] = request.method
        captured["url"] = str(request.url)
        captured["body"] = json.loads(request.content.decode("utf-8"))
        return httpx.Response(200, json={"ok": True})

    transport = httpx.MockTransport(handler)
    with httpx.Client(transport=transport) as client:
        sink = TelegramAlertSink(
            bot_token="12345:SUPER_SECRET_BOT_TOKEN",
            chat_id="424242",
            client=client,
        )
        sink.send(_alert())

    assert captured["method"] == "POST"
    assert captured["url"] == "https://api.telegram.org/bot12345:SUPER_SECRET_BOT_TOKEN/sendMessage"
    body = captured["body"]
    assert isinstance(body, dict)
    assert body["chat_id"] == "424242"
    assert "SEVERE" in str(body["text"])
    assert "USD" in str(body["text"])


def test_telegram_alert_sink_http_500_does_not_leak_bot_token() -> None:
    secret = "99999:DO_NOT_LEAK_THIS_TOKEN"
    transport = httpx.MockTransport(lambda req: httpx.Response(500, text="internal error"))
    with httpx.Client(transport=transport) as client:
        sink = TelegramAlertSink(bot_token=secret, chat_id="424242", client=client)
        with pytest.raises(RuntimeError) as exc_info:
            sink.send(_alert())

    assert secret not in str(exc_info.value)
    assert "500" in str(exc_info.value)


def test_null_alert_sink_send_text_is_noop() -> None:
    NullAlertSink().send_text("hello")


def test_telegram_send_text_posts_the_plain_message() -> None:
    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["body"] = json.loads(request.content.decode("utf-8"))
        return httpx.Response(200, json={"ok": True})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        TelegramAlertSink(bot_token="1:T", chat_id="42", client=client).send_text("Desk halted")
    assert captured["body"] == {"chat_id": "42", "text": "Desk halted"}


def test_telegram_send_text_failure_does_not_leak_the_token() -> None:
    secret = "99999:DO_NOT_LEAK_THIS_TOKEN"
    transport = httpx.MockTransport(lambda req: httpx.Response(502, text="bad gateway"))
    with httpx.Client(transport=transport) as client:
        sink = TelegramAlertSink(bot_token=secret, chat_id="42", client=client)
        with pytest.raises(RuntimeError) as exc_info:
            sink.send_text("x")
    assert secret not in str(exc_info.value) and "502" in str(exc_info.value)
