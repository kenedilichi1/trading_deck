"""`desk dashboard`: binds loopback only; --openapi writes the schema and does not serve."""

import argparse
import json
from pathlib import Path

import pytest

from desk.entrypoints import cli
from desk.entrypoints.dashboard_cli import register


class Served:
    def __init__(self) -> None:
        self.calls: list[tuple[str, int]] = []

    def __call__(self, app: object, host: str, port: int) -> None:
        self.calls.append((host, port))


def parse(served: Served, tmp_path: Path, *argv: str) -> int:
    parser = argparse.ArgumentParser(prog="desk")
    register(parser.add_subparsers(required=True), runtime_dir=tmp_path / "runtime", serve=served)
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
