"""The runner's read-only check of every open testnet position's stop, and its kill path."""

from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import pytest

from desk.entrypoints.api.jobs.runner import DeskJobRunner
from desk.risk.infrastructure.kill_switch import flag_engaged
from desk.trading.infrastructure.gateio_broker import GateBroker, GateBrokerError, GateCredentials

NOW = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)


class _Alerts:
    def __init__(self) -> None:
        self.messages: list[str] = []

    def notify(self, message: str) -> None:
        self.messages.append(message)

    def reset_repeat_guard(self) -> None:
        return None


def _runner(
    tmp_path: Path,
    http: Any,
    *,
    keys: bool = True,
    notifier: _Alerts | None = None,
) -> DeskJobRunner:
    env = tmp_path / ".env"
    env.write_text("GATE_TESTNET_API_KEY=k\nGATE_TESTNET_API_SECRET=SECRETVALUE\n" if keys else "")
    runtime = tmp_path / "runtime"
    runtime.mkdir()

    def factory(creds: GateCredentials) -> GateBroker:
        return GateBroker(account_mode="testnet", credentials=creds, http_request=http)

    return DeskJobRunner(
        strategies_root=tmp_path,
        data_root=tmp_path,
        reports_dir=tmp_path,
        replays_dir=runtime / "replays",
        registry_factory=lambda: {},
        policy_loader=lambda: cast(Any, None),
        source_factory=lambda _root: cast(Any, None),
        today=lambda: NOW.date(),
        clock=lambda: NOW,
        gateio_broker_factory=factory,
        crypto_flag=runtime / "KILL_CRYPTO",
        global_flag=lambda: runtime / "KILL",
        env_path=env,
        strategy_pauses=cast(Any, None),
        notifier=notifier,
    )


def _http(stop_for: set[str], contracts: tuple[str, ...] = ("SOL_USDT", "BTC_USDT")) -> Any:
    def http(method: str, url: str, headers: dict[str, str], data: Any) -> Any:
        if url.endswith("/futures/usdt/positions"):
            return [
                {"contract": c, "size": 1, "entry_price": "100", "unrealised_pnl": "0"}
                for c in contracts
            ]
        if url.endswith("/futures/usdt/price_orders"):
            return [
                {
                    "id": i,
                    "initial": {"contract": c, "reduce_only": True, "close": True},
                    "trigger": {"price": "90", "rule": 2},
                }
                for i, c in enumerate(sorted(stop_for), 1)
            ]
        raise AssertionError(url)

    return http


def test_it_names_a_position_on_a_symbol_no_lane_covers(tmp_path: Path) -> None:
    runner = _runner(tmp_path, _http({"BTC_USDT"}))
    assert runner.open_positions_missing_stop() == ("SOLUSDT",)


def test_it_reports_nothing_when_every_position_is_protected(tmp_path: Path) -> None:
    runner = _runner(tmp_path, _http({"BTC_USDT", "SOL_USDT"}))
    assert runner.open_positions_missing_stop() == ()


def test_a_failed_query_raises_and_missing_keys_raise(tmp_path: Path) -> None:
    def down(method: str, url: str, headers: dict[str, str], data: Any) -> Any:
        raise GateBrokerError("Gate.io HTTP 503")

    (tmp_path / "a").mkdir()
    with pytest.raises(GateBrokerError):
        _runner(tmp_path / "a", down).open_positions_missing_stop()
    (tmp_path / "b").mkdir()
    with pytest.raises(RuntimeError, match="GATE_TESTNET"):
        _runner(tmp_path / "b", down, keys=False).open_positions_missing_stop()


def test_engaging_writes_the_flag_scrubs_secrets_and_alerts_once(tmp_path: Path) -> None:
    alerts = _Alerts()
    runner = _runner(tmp_path, _http(set()), notifier=alerts)
    runner.engage_crypto_kill_switch("position_stop_missing: SOLUSDT SECRETVALUE", NOW)
    flag = tmp_path / "runtime" / "KILL_CRYPTO"
    assert flag_engaged(flag)
    assert "SECRETVALUE" not in flag.read_text()
    assert len(alerts.messages) == 1 and "SOLUSDT" in alerts.messages[0]
    runner.engage_crypto_kill_switch("again", NOW)  # already engaged: no second alert
    assert len(alerts.messages) == 1


def test_a_transport_failure_of_the_query_is_an_unreachable_exchange(tmp_path: Path) -> None:
    from desk.entrypoints.runners.network import ExchangeUnreachable
    from desk.trading.infrastructure.gateio_broker import GateTransportError

    def down(method: str, url: str, headers: dict[str, str], data: Any) -> Any:
        raise GateTransportError("Gate.io HTTP 503 SECRETVALUE")

    with pytest.raises(ExchangeUnreachable) as exc_info:
        _runner(tmp_path, down).open_positions_missing_stop()
    assert "SECRETVALUE" not in str(exc_info.value)


def test_a_failed_flag_write_alerts_that_the_switch_is_not_engaged_and_raises(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def cannot_write(path: Path, reason: str, now: datetime) -> bool:
        raise OSError("disk full")

    monkeypatch.setattr("desk.entrypoints.api.jobs.runner.write_flag", cannot_write)
    alerts = _Alerts()
    runner = _runner(tmp_path, _http(set()), notifier=alerts)
    with pytest.raises(OSError):
        runner.engage_crypto_kill_switch("position_stop_missing: SOLUSDT", NOW)
    assert len(alerts.messages) == 1
    assert "could not be engaged" in alerts.messages[0] and "SOLUSDT" in alerts.messages[0]
