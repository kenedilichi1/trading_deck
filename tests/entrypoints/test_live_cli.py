"""Tests for `desk live` preflight checks and OAuth URL helper."""

from pathlib import Path

import pytest

from desk.entrypoints.cli import main


def _write_risk_yaml(path: Path, *, leverage: int | None = 30, kill_flag: Path) -> None:
    lev_block = f"leverage:\n  max_leverage: {leverage}\n" if leverage is not None else ""
    path.write_text(
        "account_mode: demo\n"
        "allowed_pairs:\n  - EURUSD\n"
        "per_trade:\n  risk_pct: 0.5\n  max_risk_pct: 1.0\n  require_stop_loss: true\n"
        "loss_limits:\n  daily_pct: 2\n  weekly_pct: 5\n  max_drawdown_pct: 10\n"
        "exposure:\n  max_risk_per_currency_pct: 2\n  max_open_trades: 3\n"
        "news_blackout:\n  impact: high\n  minutes_before: 30\n  minutes_after: 30\n"
        "shock:\n  severe_blocks_new_trades: true\n  elevated_size_multiplier: 0.5\n"
        f"kill_switch:\n  flag_file: {kill_flag}\n"
        f"{lev_block}"
    )


def test_live_check_only_refuses_engaged_kill_switch(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    kill_flag = tmp_path / "KILL"
    kill_flag.write_text("engaged")
    risk_yaml = tmp_path / "risk.yaml"
    _write_risk_yaml(risk_yaml, kill_flag=kill_flag)

    code = main(["live", "--risk-config", str(risk_yaml), "--check-only"])
    assert code == 1
    assert "kill switch" in capsys.readouterr().err.lower()


def test_live_check_only_refuses_unset_leverage_cap(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    risk_yaml = tmp_path / "risk.yaml"
    _write_risk_yaml(risk_yaml, leverage=None, kill_flag=tmp_path / "KILL")

    code = main(["live", "--risk-config", str(risk_yaml), "--check-only"])
    assert code == 1
    assert "leverage" in capsys.readouterr().err.lower()


def test_live_check_only_refuses_missing_ctrader_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    for key in (
        "CTRADER_CLIENT_ID",
        "CTRADER_CLIENT_SECRET",
        "CTRADER_ACCESS_TOKEN",
        "CTRADER_REFRESH_TOKEN",
        "CTRADER_ACCOUNT_ID",
    ):
        monkeypatch.delenv(key, raising=False)
    risk_yaml = tmp_path / "risk.yaml"
    _write_risk_yaml(risk_yaml, kill_flag=tmp_path / "KILL")

    code = main(["live", "--risk-config", str(risk_yaml), "--check-only"])
    assert code == 1
    assert "CTRADER_" in capsys.readouterr().err


def test_live_auth_url_prints_grant_url(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("CTRADER_CLIENT_ID", "cid-demo-99")
    monkeypatch.setenv("CTRADER_REDIRECT_URI", "http://127.0.0.1:8765/callback")
    risk_yaml = tmp_path / "risk.yaml"
    _write_risk_yaml(risk_yaml, kill_flag=tmp_path / "KILL")

    code = main(["live", "--risk-config", str(risk_yaml), "--auth-url"])
    assert code == 0
    out = capsys.readouterr().out
    assert "id.ctrader.com/my/settings/openapi/grantingaccess/" in out
    assert "client_id=cid-demo-99" in out


def test_live_check_only_succeeds_with_valid_config_and_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("CTRADER_CLIENT_ID", "cid")
    monkeypatch.setenv("CTRADER_CLIENT_SECRET", "sec")
    monkeypatch.setenv("CTRADER_ACCESS_TOKEN", "acc")
    monkeypatch.setenv("CTRADER_REFRESH_TOKEN", "ref")
    monkeypatch.setenv("CTRADER_ACCOUNT_ID", "123456")
    risk_yaml = tmp_path / "risk.yaml"
    _write_risk_yaml(risk_yaml, kill_flag=tmp_path / "KILL")

    code = main(["live", "--risk-config", str(risk_yaml), "--check-only"])
    assert code == 0
    out = capsys.readouterr().out
    assert "demo.ctraderapi.com:5036" in out


def test_live_auth_url_fails_when_client_id_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("CTRADER_CLIENT_ID", raising=False)
    risk_yaml = tmp_path / "risk.yaml"
    _write_risk_yaml(risk_yaml, kill_flag=tmp_path / "KILL")

    code = main(["live", "--risk-config", str(risk_yaml), "--auth-url"])
    assert code == 1
    assert "CTRADER_CLIENT_ID" in capsys.readouterr().err


def test_live_exchange_code_writes_tokens_without_printing_secrets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from desk.trading.infrastructure.ctrader.oauth import OAuthTokenSet

    monkeypatch.setenv("CTRADER_CLIENT_ID", "cid")
    monkeypatch.setenv("CTRADER_CLIENT_SECRET", "sec")
    env_file = tmp_path / ".env"
    env_file.write_text("CTRADER_CLIENT_ID=cid\n")

    def fake_exchange(**_: object) -> OAuthTokenSet:
        return OAuthTokenSet(
            access_token="secret-acc-token",
            refresh_token="secret-ref-token",
            expires_in=2628000,
        )

    monkeypatch.setattr("desk.entrypoints.live_cli.exchange_code", fake_exchange)
    code = main(["live", "--exchange-code", "my-auth-code", "--env-file", str(env_file)])
    assert code == 0
    out = capsys.readouterr().out
    assert "secret-acc-token" not in out
    assert "secret-ref-token" not in out
    content = env_file.read_text()
    assert "CTRADER_ACCESS_TOKEN=secret-acc-token" in content
    assert "CTRADER_REFRESH_TOKEN=secret-ref-token" in content
