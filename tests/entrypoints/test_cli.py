from pathlib import Path

import pytest

from desk.entrypoints.cli import main
from desk.risk.infrastructure.policy_file import RISK_POLICY_PATH


def test_check_reports_demo_mode(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["check"]) == 0
    out = capsys.readouterr().out
    assert "account mode:   DEMO" in out
    assert "EURUSD" in out


@pytest.mark.parametrize("text", ["account_mode: live\n", "account_mode: [demo\n"])
def test_check_fails_closed_on_bad_policy(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], text: str
) -> None:
    bad = tmp_path / "risk.yaml"
    bad.write_text(text)
    assert main(["check", "--risk-config", str(bad)]) == 1
    assert "no trading allowed" in capsys.readouterr().err


def test_check_shows_engaged_kill_switch(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    flag = tmp_path / "KILL"
    flag.touch()
    policy = tmp_path / "risk.yaml"
    policy.write_text(
        RISK_POLICY_PATH.read_text().replace("flag_file: runtime/KILL", f"flag_file: {flag}")
    )
    assert main(["check", "--risk-config", str(policy)]) == 0
    assert "kill switch:    ENGAGED" in capsys.readouterr().out


def test_init_db_migrates(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = tmp_path / "desk.db"
    assert main(["init-db", "--db", str(db)]) == 0
    assert db.exists()
    assert "schema version 1" in capsys.readouterr().out


def test_data_commands_are_wired(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code = main(["data", "status", "--symbol", "EURUSD", "--root", str(tmp_path)])
    assert code in (0, 1)  # an empty store may report "nothing stored"
    assert "EURUSD" in capsys.readouterr().out
