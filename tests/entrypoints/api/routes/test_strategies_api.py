"""GET /api/strategies: the baselines and the inbox, with validation and the latest backtest."""

from pathlib import Path
from typing import Any

import pytest
import yaml

from tests.entrypoints.api.api_fixtures import Runtime
from tests.entrypoints.api.jobs.job_wiring import Wired
from tests.strategies.domain.test_spec import valid_raw


@pytest.fixture
def wired(runtime: Runtime, tmp_path: Path) -> Wired:
    return Wired(runtime, tmp_path / "tree")


def listing(wired: Wired) -> dict[str, Any]:
    body: list[dict[str, Any]] = wired.client.get("/api/strategies").json()["strategies"]
    return {s["path"]: s for s in body}


def test_the_baselines_are_listed_with_their_details(wired: Wired) -> None:
    entries = listing(wired)
    assert sorted(p for p in entries if "baselines" in p) == [
        f"strategies/baselines/{n}.yaml"
        for n in (
            "bollinger_reversion",
            "daily_trend_carry",
            "ema_crossover",
            "london_breakout",
            "turtle_breakout",
        )
    ]
    ema = entries["strategies/baselines/ema_crossover.yaml"]
    assert ema["group"] == "baseline" and ema["name"] == "ema_crossover"
    assert ema["status"] == "ok" and ema["errors"] == [] and ema["pairs"]
    assert ema["timeframe"] in ("M15", "H1", "H4", "D1")
    assert ema["latest_backtest"] is None


def test_an_inbox_spec_names_the_baselines_it_must_beat(wired: Wired) -> None:
    raw = valid_raw()
    raw["name"] = "mine"
    (wired.strategies / "inbox" / "mine.yaml").write_text(yaml.safe_dump(raw, sort_keys=False))
    mine = listing(wired)["strategies/inbox/mine.yaml"]
    assert mine["group"] == "inbox" and mine["status"] == "ok"
    assert mine["baselines_to_beat"]["EURUSD"] == ["ema_crossover"]


def test_an_invalid_spec_shows_its_errors(wired: Wired) -> None:
    (wired.strategies / "inbox" / "bad.yaml").write_text("name: bad\n")
    (wired.strategies / "inbox" / "broken.yaml").write_text("name: [")
    entries = listing(wired)
    bad = entries["strategies/inbox/bad.yaml"]
    assert bad["status"] == "invalid" and bad["errors"] and bad["name"] == "bad"
    broken = entries["strategies/inbox/broken.yaml"]
    assert broken["status"] == "invalid" and broken["errors"] and broken["name"] == "broken"


def test_a_symlink_out_of_strategies_is_not_followed(wired: Wired, tmp_path: Path) -> None:
    outside = tmp_path / "outside.yaml"
    outside.write_text("name: outside\n")
    (wired.strategies / "inbox" / "link.yaml").symlink_to(outside)
    assert "strategies/inbox/link.yaml" not in listing(wired)


def test_the_latest_backtest_report_is_attached_to_its_strategy(wired: Wired) -> None:
    wired.run("data_fetch", {"symbol": "EURUSD", "start": "2024-01-08", "end": "2024-01-09"})
    job = wired.run("backtest", {"spec": "strategies/baselines/london_breakout.yaml"})
    assert job["status"] == "done", job
    entries = listing(wired)
    latest = entries["strategies/baselines/london_breakout.yaml"]["latest_backtest"]
    assert latest["pair"] == "EURUSD" and "net_pnl" in latest["metrics"]
    assert latest["report_json"] == job["result"]["runs"][0]["report_json"]
    assert entries["strategies/baselines/ema_crossover.yaml"]["latest_backtest"] is None


def test_it_needs_no_session(runtime: Runtime, tmp_path: Path) -> None:
    from tests.entrypoints.api.api_fixtures import make_client

    wired_client = make_client(runtime, strategies_root=Wired(runtime, tmp_path / "t").strategies)
    assert wired_client.get("/api/strategies").status_code == 200
