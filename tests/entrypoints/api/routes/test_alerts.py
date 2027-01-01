"""Owner alerts through the running app: status, the owner's test button, and the kill switch."""

from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from desk.market_data.domain.bar import Timeframe
from desk.market_data.infrastructure.parquet_store import ParquetBarStore
from desk.trading.infrastructure.gateio_broker import GateBroker
from tests.entrypoints.alert_fakes import RecordingSink
from tests.entrypoints.api.routes.test_crypto import (
    NOW,
    _crypto_policy,
    _make_client,
    _write_breakout_strategy,
    _write_testnet_env,
)
from tests.entrypoints.api.routes.test_crypto_position_ownership import (
    Exchange,
    exit_bars,
    run_step,
)


def test_status_says_not_configured_without_telegram(tmp_path: Path) -> None:
    client = _make_client(tmp_path)
    assert client.get("/api/alerts/status").json() == {
        "configured": False,
        "channel": None,
        "last_sent_at": None,
        "last_error": None,
    }


def test_status_says_configured_when_the_env_file_has_telegram_and_sends_nothing(
    tmp_path: Path,
) -> None:
    env = tmp_path / "test.env"
    env.write_text("TELEGRAM_BOT_TOKEN=123456:ABCDEFGHIJKLMNOPQRSTUVWXYZ\nTELEGRAM_CHAT_ID=42\n")
    client = _make_client(tmp_path, env_path=env)
    body = client.get("/api/alerts/status").json()
    assert body["configured"] is True and body["channel"] == "telegram"
    assert body["last_sent_at"] is None and body["last_error"] is None
    assert "ABCDEFGH" not in str(body)


def test_the_test_endpoint_sends_exactly_one_message_and_updates_the_status(
    tmp_path: Path,
) -> None:
    sink = RecordingSink()
    client = _make_client(tmp_path, alert_sink=sink)
    response = client.post("/api/alerts/test")
    assert response.status_code == 200
    assert len(sink.sent) == 1
    body = response.json()
    assert body["configured"] is True and body["last_sent_at"] is not None
    assert client.get("/api/alerts/status").json()["last_sent_at"] == body["last_sent_at"]


def test_the_test_endpoint_reports_a_failed_delivery_without_an_error_status(
    tmp_path: Path,
) -> None:
    client = _make_client(tmp_path, alert_sink=RecordingSink(fail=True))
    response = client.post("/api/alerts/test")
    assert response.status_code == 200
    assert "ConnectError" in response.json()["last_error"]


def test_the_test_endpoint_sends_nothing_when_not_configured(tmp_path: Path) -> None:
    client = _make_client(tmp_path)
    assert client.post("/api/alerts/test").json()["configured"] is False


def test_the_test_endpoint_needs_a_session_when_sign_in_is_on(tmp_path: Path) -> None:
    sink = RecordingSink()
    client = _make_client(tmp_path, alert_sink=sink, require_sign_in=True, session_token="s3cret")
    assert client.post("/api/alerts/test").status_code == 401
    assert sink.sent == []


def kill_client(tmp_path: Path, sink: Any) -> TestClient:
    exchange = Exchange(with_stop=False)  # a position without its stop: the desk kills itself
    client = _make_client(
        tmp_path,
        strategies_root=_write_breakout_strategy(tmp_path),
        crypto_policy_loader=lambda: _crypto_policy("testnet"),
        env_path=_write_testnet_env(tmp_path),
        gateio_preflight_factory=lambda creds: GateBroker(
            account_mode="testnet",
            credentials=creds,
            http_request=exchange,
            kill_switch_check=lambda: False,
            clock=lambda: NOW,
        ),
        alert_sink=sink,
    )
    ParquetBarStore(tmp_path / "data").write("BTCUSDT", Timeframe.H4, exit_bars())
    return client


def test_the_desk_engaging_the_crypto_kill_switch_sends_one_alert(tmp_path: Path) -> None:
    sink = RecordingSink()
    client = kill_client(tmp_path, sink)
    res = run_step(client)
    assert res["kill_switch_triggered"] is True
    assert (tmp_path / "runtime" / "KILL_CRYPTO").exists()
    client.app.state.notifier.flush()  # type: ignore[attr-defined]
    (message,) = sink.sent
    assert "kill switch" in message.lower() and "stop-loss" in message


def test_a_broken_sink_does_not_change_the_kill_switch_outcome(tmp_path: Path) -> None:
    client = kill_client(tmp_path, RecordingSink(fail=True))
    res = run_step(client)
    client.app.state.notifier.flush()  # type: ignore[attr-defined]
    assert res["kill_switch_triggered"] is True and res["halted"] is True
    assert "ConnectError" in client.get("/api/alerts/status").json()["last_error"]
    assert (tmp_path / "runtime" / "KILL_CRYPTO").exists()


def test_the_kill_flag_is_on_disk_by_the_time_the_alert_goes_out(tmp_path: Path) -> None:
    flag = tmp_path / "runtime" / "KILL_CRYPTO"
    seen: list[bool] = []

    class FlagCheckingSink(RecordingSink):
        def send_text(self, message: str) -> None:
            seen.append(flag.exists())
            super().send_text(message)

    client = kill_client(tmp_path, FlagCheckingSink())
    run_step(client)
    client.app.state.notifier.flush()  # type: ignore[attr-defined]
    assert seen == [True]


def test_no_kill_alert_when_the_switch_was_already_engaged(tmp_path: Path) -> None:
    sink = RecordingSink()
    client = kill_client(tmp_path, sink)
    flag = tmp_path / "runtime" / "KILL_CRYPTO"
    flag.parent.mkdir(parents=True, exist_ok=True)
    flag.write_text("2026-03-20T00:00:00+00:00 owner engaged it\n")
    run_step(client)
    client.app.state.notifier.flush()  # type: ignore[attr-defined]
    assert sink.sent == []
    assert flag.read_text().endswith("owner engaged it\n")


def test_the_test_endpoint_is_limited_to_one_per_thirty_seconds(tmp_path: Path) -> None:
    from datetime import timedelta

    sink = RecordingSink()
    now = [NOW]
    client = _make_client(tmp_path, alert_sink=sink, clock=lambda: now[0])
    assert client.post("/api/alerts/test").status_code == 200
    now[0] += timedelta(seconds=29)
    limited = client.post("/api/alerts/test")
    assert limited.status_code == 429 and "30 seconds" in limited.json()["detail"]
    assert len(sink.sent) == 1
    now[0] += timedelta(seconds=2)
    assert client.post("/api/alerts/test").status_code == 200
    assert len(sink.sent) == 2


def test_the_app_starts_with_an_unreadable_env_file_and_the_status_says_why(
    tmp_path: Path,
) -> None:
    env = tmp_path / "bad.env"
    env.write_bytes(b"TELEGRAM_BOT_TOKEN=\xff\xfe\n")
    client = _make_client(tmp_path, env_path=env)
    body = client.get("/api/alerts/status").json()
    assert body["configured"] is False and "could not be read" in body["last_error"]
    assert client.get("/api/crypto/autopilot").status_code == 200  # the app is up
