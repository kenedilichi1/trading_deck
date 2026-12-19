"""`desk kill`, tested through its own parser (cli.py wires register() into `desk`).

Every test uses a flag file and database under tmp_path, never runtime/KILL.
"""

import argparse
import io
import sqlite3
from collections.abc import Callable
from pathlib import Path

import pytest
import yaml

from desk.entrypoints import kill_cli
from tests.risk.risk_fixtures import policy_dict, utc

NOW = utc("2026-12-02 10:00")
Main = Callable[[list[str]], int]


class Desk:
    def __init__(self, tmp_path: Path, confirm: Callable[[str], str] | None = None) -> None:
        self.flag = tmp_path / "runtime" / "KILL"
        self.fallback = tmp_path / "fallback" / "KILL"
        self.db = tmp_path / "desk.db"
        self.risk = tmp_path / "risk.yaml"
        raw = policy_dict() | {"kill_switch": {"flag_file": str(self.flag)}}
        self.risk.write_text(yaml.safe_dump(raw))
        parser = argparse.ArgumentParser(prog="desk")
        commands = parser.add_subparsers(required=True)
        kill_cli.register(
            commands,
            risk_config=self.risk,
            db_path=self.db,
            fallback_flag=self.fallback,
            clock=lambda: NOW,
            confirm=confirm,
        )
        self.parser = parser

    def __call__(self, argv: list[str]) -> int:
        args = self.parser.parse_args(argv)
        code: int = args.handler(args)
        return code

    def events(self) -> list[tuple[str, str]]:
        conn = sqlite3.connect(self.db)
        try:
            return [(k, d) for k, d in conn.execute("SELECT kind, detail FROM events ORDER BY seq")]
        finally:
            conn.close()


def typed(word: str) -> Callable[[str], str]:
    def answer(prompt: str) -> str:
        assert "CLEAR" in prompt
        return word

    return answer


# --- engage ---------------------------------------------------------------------------------


def test_kill_engages_with_a_reason(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    desk = Desk(tmp_path)
    assert desk(["kill", "--reason", "broker outage"]) == 0
    assert desk.flag.exists()
    assert "broker outage" in desk.flag.read_text()
    assert desk.events() == [("kill_switch_engaged", "broker outage")]
    assert "ENGAGED" in capsys.readouterr().out


def test_kill_without_a_reason_records_a_default(tmp_path: Path) -> None:
    desk = Desk(tmp_path)
    assert desk(["kill"]) == 0
    assert desk.events()[0][1] != ""


def test_kill_when_engaged_says_so_and_keeps_the_first_reason(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    desk = Desk(tmp_path)
    desk(["kill", "--reason", "first"])
    assert desk(["kill", "--reason", "second"]) == 0
    assert "already" in capsys.readouterr().out
    assert desk.events() == [("kill_switch_engaged", "first")]


def test_kill_with_an_invalid_risk_config_still_engages_the_default_flag(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    desk = Desk(tmp_path)
    desk.risk.write_text("account_mode: [demo\n")
    assert desk(["kill", "--reason", "config broken"]) == 0
    assert desk.fallback.exists()
    assert "risk config" in capsys.readouterr().err.lower()


# --- status ---------------------------------------------------------------------------------


def test_status_when_off(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    desk = Desk(tmp_path)
    assert desk(["kill", "--status"]) == 0
    out = capsys.readouterr().out
    assert "off" in out
    assert str(desk.flag) in out
    assert not desk.db.exists()  # status never opens the database


def test_status_when_engaged_shows_the_reason(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    desk = Desk(tmp_path)
    desk(["kill", "--reason", "broker outage"])
    capsys.readouterr()
    assert desk(["kill", "--status"]) == 0
    out = capsys.readouterr().out
    assert "ENGAGED" in out
    assert "broker outage" in out


def test_status_with_an_invalid_risk_config_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    desk = Desk(tmp_path)
    desk.risk.write_text("account_mode: [demo\n")
    assert desk(["kill", "--status"]) == 1
    assert "no trading allowed" in capsys.readouterr().err


# --- clear (owner only) ---------------------------------------------------------------------


def test_clear_refuses_without_an_interactive_terminal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    desk = Desk(tmp_path)  # no confirm hook: the real terminal check applies
    desk(["kill"])
    monkeypatch.setattr("sys.stdin", io.StringIO("CLEAR\n"))  # piped, not a TTY
    assert desk(["kill", "--clear"]) == 2
    assert desk.flag.exists()
    assert "interactive" in capsys.readouterr().err


def test_clear_after_typing_clear(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    desk = Desk(tmp_path, confirm=typed("CLEAR\n"))
    desk(["kill", "--reason", "drill"])
    assert desk(["kill", "--clear", "--reason", "drill over"]) == 0
    assert not desk.flag.exists()
    assert desk.events()[-1] == ("kill_switch_cleared", "drill over")
    assert "cleared" in capsys.readouterr().out


@pytest.mark.parametrize("word", ["clear", "yes", "CLEAR please", "", " CLEA R"])
def test_clear_needs_exactly_the_word_clear(tmp_path: Path, word: str) -> None:
    desk = Desk(tmp_path, confirm=typed(word))
    desk(["kill"])
    assert desk(["kill", "--clear"]) == 1
    assert desk.flag.exists()
    assert [kind for kind, _ in desk.events()] == ["kill_switch_engaged"]


def test_clear_treats_end_of_input_as_no(tmp_path: Path) -> None:
    def eof(prompt: str) -> str:
        raise EOFError

    desk = Desk(tmp_path, confirm=eof)
    desk(["kill"])
    assert desk(["kill", "--clear"]) == 1
    assert desk.flag.exists()


def test_clear_when_off_does_nothing(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    def never(prompt: str) -> str:
        raise AssertionError("must not prompt")

    desk = Desk(tmp_path, confirm=never)
    assert desk(["kill", "--clear"]) == 0
    assert "not engaged" in capsys.readouterr().out


def test_clear_refuses_with_an_invalid_risk_config(tmp_path: Path) -> None:
    desk = Desk(tmp_path, confirm=typed("CLEAR"))
    desk(["kill"])
    desk.risk.write_text("account_mode: [demo\n")
    assert desk(["kill", "--clear"]) == 1
    assert desk.flag.exists()


# --- flatten and argument rules -------------------------------------------------------------


def test_flatten_is_not_available_yet(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    desk = Desk(tmp_path)
    assert desk(["kill", "--flatten"]) == 2
    captured = capsys.readouterr()
    assert "available from the replay/live loop in task D" in captured.out + captured.err
    assert not desk.flag.exists()


@pytest.mark.parametrize(
    "argv", [["kill", "--status", "--clear"], ["kill", "--clear", "--flatten"]]
)
def test_modes_are_exclusive(tmp_path: Path, argv: list[str]) -> None:
    with pytest.raises(SystemExit) as exit_info:
        Desk(tmp_path)(argv)
    assert exit_info.value.code == 2


def test_kill_engages_even_when_the_database_cannot_be_opened(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    desk = Desk(tmp_path)
    desk.db.mkdir()  # a directory where the database file should be
    assert desk(["kill", "--reason", "db down"]) == 1
    assert desk.flag.exists()
    assert "db down" in desk.flag.read_text()
    assert "not recorded" in capsys.readouterr().err
