"""Reading a .env file the way the broker commands and the live charts need it."""

from pathlib import Path

import pytest

from desk.entrypoints.runners.env import read_dotenv


def test_a_missing_file_gives_the_process_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DESK_TEST_KEY", "from-process")
    env = read_dotenv(tmp_path / "absent.env")
    assert env["DESK_TEST_KEY"] == "from-process"


def test_the_file_adds_keys_the_process_does_not_have(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("DESK_NEW_KEY", raising=False)
    path = tmp_path / ".env"
    path.write_text("DESK_NEW_KEY=from-file\n", encoding="utf-8")
    assert read_dotenv(path)["DESK_NEW_KEY"] == "from-file"


def test_a_value_already_in_the_process_wins_over_the_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DESK_TEST_KEY", "from-process")
    path = tmp_path / ".env"
    path.write_text("DESK_TEST_KEY=from-file\n", encoding="utf-8")
    assert read_dotenv(path)["DESK_TEST_KEY"] == "from-process"


def test_an_empty_process_value_is_filled_from_the_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DESK_TEST_KEY", "")
    path = tmp_path / ".env"
    path.write_text("DESK_TEST_KEY=from-file\n", encoding="utf-8")
    assert read_dotenv(path)["DESK_TEST_KEY"] == "from-file"


def test_comments_blank_lines_and_lines_without_equals_are_ignored(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for key in ("DESK_A", "DESK_B"):
        monkeypatch.delenv(key, raising=False)
    path = tmp_path / ".env"
    path.write_text("# a comment\n\nnot a pair\nDESK_A=1\n  DESK_B = 2  \n", encoding="utf-8")
    env = read_dotenv(path)
    assert (env["DESK_A"], env["DESK_B"]) == ("1", "2")
    assert "not a pair" not in env


def test_surrounding_quotes_are_stripped_and_later_equals_signs_kept(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for key in ("DESK_Q", "DESK_S", "DESK_EQ"):
        monkeypatch.delenv(key, raising=False)
    path = tmp_path / ".env"
    path.write_text("DESK_Q=\"double\"\nDESK_S='single'\nDESK_EQ=a=b\n", encoding="utf-8")
    env = read_dotenv(path)
    assert (env["DESK_Q"], env["DESK_S"], env["DESK_EQ"]) == ("double", "single", "a=b")
