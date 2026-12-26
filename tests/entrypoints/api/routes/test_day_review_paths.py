"""GET /api/day-review: every way it can answer, with an in-memory bar store.

The golden file is the response for the repo's own strategies over fixed random-walk bars,
recorded before the evaluation moved out of the API layer.
"""

import json
import logging
from collections.abc import Iterable, Mapping
from datetime import date, datetime
from pathlib import Path
from typing import Any

import pandas as pd
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from desk.entrypoints.api.routes.day_review import day_review_router
from desk.market_data.domain.bar import StoredTimeframe, Timeframe
from desk.market_data.domain.bars import empty_bars
from desk.strategies.domain.blocks.base import BlockDefinition
from desk.strategies.domain.blocks.registry import BLOCKS
from tests.bar_fixtures import random_walk_bars

STRATEGIES = Path(__file__).resolve().parents[4] / "strategies"
GOLDEN = Path(__file__).with_name("day_review_golden.json")


class _Store:
    """The BarStore port over frames held in memory; a timeframe in `broken` fails to read."""

    def __init__(
        self,
        frames: Mapping[Timeframe, pd.DataFrame] | None = None,
        broken: Iterable[Timeframe] = (),
    ) -> None:
        self._frames = dict(frames or {})
        self._broken = set(broken)

    def read(
        self,
        symbol: str,
        timeframe: StoredTimeframe,
        start: datetime | None = None,
        end: datetime | None = None,
    ) -> pd.DataFrame:
        if Timeframe(timeframe) in self._broken:
            raise OSError("boom")
        return self._frames.get(Timeframe(timeframe), empty_bars())

    def write(self, symbol: str, timeframe: StoredTimeframe, bars: pd.DataFrame) -> None:
        raise NotImplementedError

    def days(self, symbol: str) -> set[date]:
        raise NotImplementedError

    def record_source(self, symbol: str, days: Iterable[date], source: str) -> None:
        raise NotImplementedError

    def sources(
        self, symbol: str, start: datetime | None = None, end: datetime | None = None
    ) -> set[str]:
        raise NotImplementedError


def _client(
    store: _Store,
    registry: Mapping[str, BlockDefinition] = BLOCKS,
    strategies_root: Path = STRATEGIES,
) -> TestClient:
    app = FastAPI()
    app.include_router(day_review_router(lambda: store, lambda: registry, strategies_root))
    return TestClient(app)


def _frames() -> dict[Timeframe, pd.DataFrame]:
    return {
        Timeframe.M15: random_walk_bars(1200, seed=2, freq="15min", start="2026-01-01 00:00"),
        Timeframe.H1: random_walk_bars(400, seed=1, freq="1h", start="2026-01-01 00:00"),
        Timeframe.H4: random_walk_bars(300, seed=3, freq="4h", start="2026-01-01 00:00"),
        Timeframe.D1: random_walk_bars(300, seed=4, freq="1D", start="2025-06-01 00:00"),
    }


def test_an_unknown_pair_answers_with_a_warning() -> None:
    body = _client(_Store()).get("/api/day-review", params={"symbol": "xyzabc"}).json()
    assert body["symbol"] == "XYZABC"
    assert body["review_date"] is None
    assert body["strategies"] == []
    assert body["consensus"]["note"] == "Unknown pair XYZABC."
    assert "Unknown pair XYZABC." in body["warnings"][0]
    assert "EURUSD" in body["available_pairs"]


def test_an_empty_store_says_to_fetch_bars() -> None:
    body = _client(_Store()).get("/api/day-review").json()
    assert body["review_date"] is None
    assert body["consensus"]["note"] == "No stored bars yet."
    assert body["warnings"] == [
        "No EURUSD bars stored yet. Open Market data to fetch or rebuild bars."
    ]


def test_the_latest_day_comes_from_the_first_timeframe_that_has_bars() -> None:
    frames = {Timeframe.H4: _frames()[Timeframe.H4]}
    body = _client(_Store(frames)).get("/api/day-review").json()
    assert body["review_date"] == frames[Timeframe.H4].index[-1].date().isoformat()


def test_a_timeframe_that_fails_to_read_is_skipped_and_logged(
    caplog: pytest.LogCaptureFixture,
) -> None:
    frames = _frames()
    with caplog.at_level(logging.WARNING):
        body = _client(_Store(frames, broken=[Timeframe.H1])).get("/api/day-review").json()
    assert body["review_date"] == frames[Timeframe.M15].index[-1].date().isoformat()  # not H1
    assert any("cannot read EURUSD" in r.getMessage() for r in caplog.records)


def test_a_store_failure_for_one_strategy_is_reported_not_raised() -> None:
    body = (
        _client(_Store(_frames(), broken=[Timeframe.D1]))
        .get("/api/day-review", params={"date": "2026-01-10"})
        .json()
    )
    failed = [s for s in body["strategies"] if s["status"] == "error"]
    assert failed
    assert all(s["note"] == "Could not read EURUSD D1 bars: boom" for s in failed)
    assert all(s["signals"] == [] for s in failed)


def test_a_day_before_any_stored_bar_has_no_data() -> None:
    body = _client(_Store(_frames())).get("/api/day-review", params={"date": "2020-01-01"}).json()
    notes = {s["note"] for s in body["strategies"] if s["timeframe"] == "H1"}
    assert notes == {"No EURUSD H1 bars on or before 2020-01-01."}
    assert body["consensus"]["note"] == "No permitted signals across strategies on 2020-01-01."


def test_a_timeframe_with_no_bars_at_all_has_no_data() -> None:
    body = _client(_Store({Timeframe.H1: _frames()[Timeframe.H1]})).get("/api/day-review").json()
    notes = {s["note"] for s in body["strategies"] if s["timeframe"] == "D1"}
    assert notes == {"No EURUSD D1 bars stored yet."}


def test_a_day_with_no_bars_inside_the_window_is_ok_with_a_note() -> None:
    frames = {Timeframe.H1: random_walk_bars(100, seed=1, freq="1h", start="2026-01-01 00:00")}
    body = _client(_Store(frames)).get("/api/day-review", params={"date": "2026-01-20"}).json()
    h1 = [s for s in body["strategies"] if s["timeframe"] == "H1"]
    assert h1
    assert {s["status"] for s in h1} == {"ok"}
    assert {s["note"] for s in h1} == {"No H1 bars on 2026-01-20 (market closed or gap)."}


def test_a_block_the_registry_cannot_build_is_an_evaluation_error() -> None:
    body = _client(_Store(_frames()), registry={}).get("/api/day-review").json()
    h1 = [s for s in body["strategies"] if s["timeframe"] == "H1"]
    assert h1
    assert {s["status"] for s in h1} == {"error"}
    assert all(s["note"].startswith("Evaluation error:") for s in h1)


def _golden_responses() -> dict[str, Any]:
    client = _client(_Store(_frames()))
    out: dict[str, Any] = {}
    for label, params in {
        "latest": {},
        "mid_january": {"date": "2026-01-09"},
        "late_january": {"date": "2026-01-16"},
        "weekend": {"date": "2026-01-17"},
    }.items():
        out[label] = client.get("/api/day-review", params=params).json()
    return out


def test_the_golden_file_covers_every_case() -> None:
    assert sorted(json.loads(GOLDEN.read_text())) == sorted(_golden_responses())


@pytest.mark.parametrize("label", ["latest", "mid_january", "late_january", "weekend"])
def test_responses_match_the_recorded_ones(label: str) -> None:
    assert _golden_responses()[label] == json.loads(GOLDEN.read_text())[label]
