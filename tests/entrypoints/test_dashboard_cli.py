"""`desk dashboard`: binds loopback only; --openapi writes the schema and does not serve."""

import argparse
import json
import re
from pathlib import Path
from typing import Any

import pytest

from desk.entrypoints import cli
from desk.entrypoints.dashboard_cli import register


class Served:
    def __init__(self) -> None:
        self.calls: list[tuple[str, int]] = []
        self.apps: list[Any] = []

    def __call__(self, app: Any, host: str, port: int) -> None:
        self.calls.append((host, port))
        self.apps.append(app)


class Browser:
    def __init__(self) -> None:
        self.opened: list[str] = []

    def __call__(self, url: str) -> None:
        self.opened.append(url)


def parse(served: Served, tmp_path: Path, *argv: str, browser: Browser | None = None) -> int:
    parser = argparse.ArgumentParser(prog="desk")
    register(
        parser.add_subparsers(required=True),
        runtime_dir=tmp_path / "runtime",
        serve=served,
        open_browser=browser or Browser(),
    )
    args = parser.parse_args(["dashboard", *argv])
    code: int = args.handler(args)
    return code


def test_it_serves_on_loopback_port_8765_by_default(tmp_path: Path) -> None:
    served = Served()
    assert parse(served, tmp_path) == 0
    assert served.calls == [("127.0.0.1", 8765)]


def test_the_port_can_change_but_not_the_host(tmp_path: Path) -> None:
    served = Served()
    assert parse(served, tmp_path, "--port", "9000") == 0
    assert served.calls == [("127.0.0.1", 9000)]
    with pytest.raises(SystemExit):
        parse(served, tmp_path, "--host", "0.0.0.0")


def test_openapi_is_written_without_serving(tmp_path: Path) -> None:
    served = Served()
    target = tmp_path / "out" / "openapi.json"
    assert parse(served, tmp_path, "--openapi", str(target)) == 0
    assert served.calls == []
    schema = json.loads(target.read_text())
    assert "/api/kill-switch" in schema["paths"]
    names = set(schema["components"]["schemas"])
    assert {"Overview", "EquityCurve", "DecisionsPage", "DecisionDetail", "TradesView"} <= names
    assert {"BarsView", "SystemView", "RunInfo", "KillSwitchState"} <= names


def test_it_is_wired_into_the_desk_command(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    target = tmp_path / "schema.json"
    assert cli.main(["dashboard", "--openapi", str(target)]) == 0
    assert json.loads(target.read_text())["openapi"].startswith("3")


def test_by_default_it_opens_the_plain_address_and_prints_no_token(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    browser = Browser()
    assert parse(Served(), tmp_path, browser=browser) == 0
    out = capsys.readouterr().out
    assert "token" not in out
    assert browser.opened == ["http://127.0.0.1:8765/"]


def test_by_default_the_served_app_needs_no_sign_in(tmp_path: Path) -> None:
    from fastapi.testclient import TestClient

    served = Served()
    parse(served, tmp_path, "--no-browser")
    client = TestClient(served.apps[0], base_url="http://127.0.0.1:8765")
    assert client.get("/api/session").json() == {"active": True, "csrf": None, "required": False}


def test_require_sign_in_prints_a_link_with_a_fresh_token_and_opens_the_browser_there(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    browser = Browser()
    assert parse(Served(), tmp_path, "--require-sign-in", browser=browser) == 0
    match = re.search(r"http://127\.0\.0\.1:8765/\?token=([\w-]{40,})", capsys.readouterr().out)
    assert match is not None
    assert browser.opened == [match.group(0)]
    again = Browser()
    parse(Served(), tmp_path, "--require-sign-in", browser=again)
    assert again.opened != browser.opened  # a new token every start


def test_require_sign_in_no_browser_prints_the_link_and_opens_nothing(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    browser = Browser()
    args = ("--require-sign-in", "--no-browser", "--port", "9100")
    assert parse(Served(), tmp_path, *args, browser=browser) == 0
    assert browser.opened == []
    assert "http://127.0.0.1:9100/?token=" in capsys.readouterr().out


def test_the_printed_token_opens_a_session_on_the_served_app(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    from fastapi.testclient import TestClient

    served = Served()
    parse(served, tmp_path, "--require-sign-in", "--no-browser")
    token = re.search(r"token=([\w-]+)", capsys.readouterr().out)
    assert token is not None
    client = TestClient(served.apps[0], base_url="http://127.0.0.1:8765")
    assert client.get("/api/session").json()["required"] is True
    assert client.post("/api/session", json={"token": "wrong"}).status_code == 401
    assert client.post("/api/session", json={"token": token.group(1)}).status_code == 200


def test_openapi_mode_prints_no_token_and_opens_nothing(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    browser = Browser()
    parse(Served(), tmp_path, "--openapi", str(tmp_path / "o.json"), browser=browser)
    assert "token" not in capsys.readouterr().out and browser.opened == []


def test_an_unwritable_openapi_path_fails_with_a_message_instead_of_a_traceback(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    blocker = tmp_path / "not-a-folder"
    blocker.write_text("a file where a folder is needed")
    served = Served()
    assert parse(served, tmp_path, "--openapi", str(blocker / "o.json")) == 1
    assert served.calls == []
    assert "could not write the OpenAPI schema" in capsys.readouterr().err
