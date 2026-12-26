"""GET /api/data/status and the rebuild_bars job."""

import zipfile
from datetime import date
from pathlib import Path
from typing import Any

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from desk.market_data.infrastructure.parquet_store import ParquetBarStore
from tests.entrypoints.api.api_fixtures import Runtime, make_client
from tests.entrypoints.api.jobs.job_wiring import finished
from tests.operations.replay_fixtures import m1_history


@pytest.fixture
def client(runtime: Runtime) -> TestClient:
    return make_client(runtime, require_sign_in=False)


def status(client: TestClient, symbol: str = "EURUSD") -> dict[str, Any]:
    body: dict[str, Any] = client.get("/api/data/status", params={"symbol": symbol}).json()
    return body


def test_status_has_a_row_per_timeframe_with_count_span_and_sources(
    client: TestClient, runtime: Runtime
) -> None:
    body = status(client)
    assert body["symbol"] == "EURUSD"
    rows = {row["timeframe"]: row for row in body["timeframes"]}
    assert list(rows) == ["M1", "M15", "H1", "H4", "D1"]
    m1 = runtime.store.read("EURUSD", "M1")
    assert rows["M1"]["bars"] == len(m1)
    assert pd.Timestamp(rows["M1"]["first_time"]) == m1.index[0]
    assert pd.Timestamp(rows["M1"]["last_time"]) == m1.index[-1]
    assert rows["H1"]["bars"] > 0
    assert body["sources"] == ["synthetic"]
    assert body["days_needing_rebuild"] == []


def test_a_symbol_without_data_has_empty_rows(client: TestClient) -> None:
    body = status(client, "GBPUSD")
    assert all(r["bars"] == 0 and r["first_time"] is None for r in body["timeframes"])
    assert body["sources"] == [] and body["days_needing_rebuild"] == []


def test_an_unknown_symbol_is_422(client: TestClient) -> None:
    assert client.get("/api/data/status", params={"symbol": "NOPE"}).status_code == 422
    assert client.get("/api/data/status").status_code == 422


def minutes_without_bars(tmp_path: Path) -> ParquetBarStore:
    """Two weekdays of M1 with no resampled bars, as a stopped fetch leaves them."""
    store = ParquetBarStore(tmp_path / "bars")
    m1 = m1_history(2)
    store.write("EURUSD", "M1", m1)
    store.record_source("EURUSD", {t.date() for t in pd.DatetimeIndex(m1.index)}, "dukascopy")
    return store


def test_days_with_minutes_but_no_hourly_bars_are_listed(runtime: Runtime, tmp_path: Path) -> None:
    store = minutes_without_bars(tmp_path)
    client = make_client(runtime, require_sign_in=False, data_root=store.root)
    body = status(client)
    days = body["days_needing_rebuild"]
    assert days and all(date.fromisoformat(d).weekday() != 5 for d in days)
    assert days == sorted(days)
    assert body["sources"] == ["dukascopy"]
    rows = {row["timeframe"]: row for row in body["timeframes"]}
    assert rows["H1"]["bars"] == 0 and rows["M1"]["bars"] > 0


def test_a_rebuild_job_builds_the_missing_bars(runtime: Runtime, tmp_path: Path) -> None:
    store = minutes_without_bars(tmp_path)
    client = make_client(runtime, require_sign_in=False, data_root=store.root)
    assert status(client)["days_needing_rebuild"]
    response = client.post(
        "/api/jobs", json={"kind": "rebuild_bars", "params": {"symbol": "EURUSD"}}
    )
    assert response.status_code == 200, response.text
    job = finished(client, response.json()["id"])
    assert job["status"] == "done", job
    assert job["result"]["kind"] == "rebuild_bars"
    assert job["result"]["symbol"] == "EURUSD" and job["result"]["days_rebuilt"] > 0
    assert job["progress"] == 1.0
    after = status(client)
    assert after["days_needing_rebuild"] == []
    assert {r["timeframe"]: r["bars"] for r in after["timeframes"]}["H1"] > 0


def test_a_rebuild_job_can_be_limited_to_dates(runtime: Runtime, tmp_path: Path) -> None:
    store = minutes_without_bars(tmp_path)
    client = make_client(runtime, require_sign_in=False, data_root=store.root)
    first = status(client)["days_needing_rebuild"][0]
    params = {"symbol": "EURUSD", "start": first, "end": first}
    response = client.post("/api/jobs", json={"kind": "rebuild_bars", "params": params})
    assert finished(client, response.json()["id"])["status"] == "done"
    assert first not in status(client)["days_needing_rebuild"]


@pytest.mark.parametrize(
    "params",
    [
        {"symbol": "NOPE"},
        {"symbol": "EURUSD", "start": "2024-02-01", "end": "2024-01-01"},
    ],
)
def test_bad_rebuild_requests_are_422(client: TestClient, params: dict[str, str]) -> None:
    body = {"kind": "rebuild_bars", "params": params}
    assert client.post("/api/jobs", json=body).status_code == 422


def test_a_rebuild_with_no_stored_minutes_fails_and_points_to_the_dashboard(
    runtime: Runtime, tmp_path: Path
) -> None:
    client = make_client(runtime, require_sign_in=False, data_root=tmp_path / "empty")
    response = client.post(
        "/api/jobs", json={"kind": "rebuild_bars", "params": {"symbol": "EURUSD"}}
    )
    job = finished(client, response.json()["id"])
    assert job["status"] == "failed"
    assert "Run" in job["error"] and "desk " not in job["error"]


def test_stage_and_import_histdata_zip_via_job(runtime: Runtime, tmp_path: Path) -> None:
    data_root = tmp_path / "data"
    client = make_client(runtime, require_sign_in=False, data_root=data_root)
    archive = tmp_path / "EURUSD_2024.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr(
            "DAT_ASCII_EURUSD_M1_2024.csv",
            "20240102 000000;1.10372;1.10380;1.10360;1.10375;0\n"
            "20240102 000100;1.10375;1.10390;1.10370;1.10385;0\n",
        )

    batch_id = "batch2024"
    staged = client.post(
        "/api/data/import-stage",
        params={"batch_id": batch_id, "filename": "EURUSD_2024.zip"},
        content=archive.read_bytes(),
    )
    assert staged.status_code == 200, staged.text
    assert staged.json()["batch_id"] == batch_id

    started = client.post(
        "/api/jobs",
        json={
            "kind": "data_import",
            "params": {"symbol": "EURUSD", "csv_format": "histdata", "batch_id": batch_id},
        },
    )
    assert started.status_code == 200, started.text
    job = finished(client, started.json()["id"])
    assert job["status"] == "done", job
    assert job["result"]["kind"] == "data_import"
    assert job["result"]["symbol"] == "EURUSD"
    assert job["result"]["assumed_spread"] is True
    assert job["result"]["days_imported"] == 1

    after = status(client, "EURUSD")
    assert after["sources"] == ["csv with assumed spread"]
    assert {r["timeframe"]: r["bars"] for r in after["timeframes"]}["M1"] == 2
    assert not (data_root / "imports" / batch_id).exists()  # cleaned up


def test_import_stage_rejects_bad_batch_id_or_extension(client: TestClient) -> None:
    bad_batch = client.post(
        "/api/data/import-stage",
        params={"batch_id": "../escape", "filename": "a.zip"},
        content=b"x",
    )
    assert bad_batch.status_code == 422
    bad_ext = client.post(
        "/api/data/import-stage",
        params={"batch_id": "ok123", "filename": "script.sh"},
        content=b"x",
    )
    assert bad_ext.status_code == 422


def test_research_split_endpoint_returns_configured_dates(client: TestClient) -> None:
    response = client.get("/api/research-split")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["data_start"] < body["train_start"] <= body["train_end"] < body["locked_test_start"]
