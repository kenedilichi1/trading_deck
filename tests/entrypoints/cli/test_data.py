import argparse
import lzma
import struct
from datetime import date
from pathlib import Path

import httpx
import pandas as pd
import pytest

from desk.entrypoints.cli import data as data_cli
from desk.market_data.domain.bar import Timeframe
from desk.market_data.domain.resample import resample
from desk.market_data.infrastructure.dukascopy import DukascopySource
from desk.market_data.infrastructure.parquet_store import ParquetBarStore
from tests.bar_fixtures import random_walk_bars

TUE = "https://datafeed.dukascopy.com/datafeed/EURUSD/2024/00/09/"
WED = "https://datafeed.dukascopy.com/datafeed/EURUSD/2024/00/10/"


def run(*argv: str) -> int:
    parser = argparse.ArgumentParser(prog="desk")
    data_cli.register(parser.add_subparsers(required=True))
    args = parser.parse_args(argv)
    code: int = args.handler(args)
    return code


def bi5(points: int, spread: int = 0) -> bytes:
    records = [
        struct.pack(
            ">5if",
            m * 60,
            points + spread,
            points + spread,
            points + spread - 5,
            points + spread + 5,
            1.0,
        )
        for m in range(60)
    ]
    return lzma.compress(b"".join(records), format=lzma.FORMAT_ALONE)


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch) -> dict[str, bytes | int]:
    """Point `data fetch` at a fake Dukascopy; tests never touch the network."""
    files: dict[str, bytes | int] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        reply = files.get(str(request.url), 404)
        if isinstance(reply, int):
            return httpx.Response(reply)
        return httpx.Response(200, content=reply)

    def fake_source(root: Path) -> DukascopySource:
        return DukascopySource(
            httpx.Client(transport=httpx.MockTransport(handler)),
            root / "raw" / "dukascopy",
            retries=0,
            sleep=lambda _: None,
            today=lambda: date(2024, 6, 1),
        )

    monkeypatch.setattr(data_cli, "dukascopy_source", fake_source)
    monkeypatch.setattr(data_cli, "utc_today", lambda: date(2024, 6, 1))
    return files


def test_fetch_stores_m1_and_every_timeframe(
    tmp_path: Path, server: dict[str, bytes | int], capsys: pytest.CaptureFixture[str]
) -> None:
    server[TUE + "BID_candles_min_1.bi5"] = bi5(110000)
    server[TUE + "ASK_candles_min_1.bi5"] = bi5(110000, spread=2)

    code = run(
        "data", "fetch", "--symbol", "EURUSD",
        "--start", "2024-01-08", "--end", "2024-01-09", "--root", str(tmp_path),
    )  # fmt: skip

    assert code == 0
    out = capsys.readouterr().out
    assert "1 fetched" in out
    assert "1 empty" in out
    store = ParquetBarStore(tmp_path)
    assert len(store.read("EURUSD", "M1")) == 60
    assert len(store.read("EURUSD", Timeframe.H1)) == 1
    assert (tmp_path / "raw" / "dukascopy" / "EURUSD").is_dir()
    assert store.sources("EURUSD") == {"dukascopy"}


def test_fetch_reports_failed_days_and_exits_non_zero(
    tmp_path: Path, server: dict[str, bytes | int], capsys: pytest.CaptureFixture[str]
) -> None:
    server[TUE + "BID_candles_min_1.bi5"] = 503
    server[WED + "BID_candles_min_1.bi5"] = bi5(110000)
    server[WED + "ASK_candles_min_1.bi5"] = bi5(110000, spread=2)

    code = run(
        "data", "fetch", "--symbol", "EURUSD",
        "--start", "2024-01-09", "--end", "2024-01-10", "--root", str(tmp_path),
    )  # fmt: skip

    assert code == 1
    out = capsys.readouterr().out
    assert "1 fetched" in out
    assert "1 failed" in out
    assert "2024-01-09" in out
    assert "HTTP 503" in out


def test_fetch_stops_at_yesterday_because_today_is_incomplete(
    tmp_path: Path,
    server: dict[str, bytes | int],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(data_cli, "utc_today", lambda: date(2024, 1, 10))

    code = run(
        "data", "fetch", "--symbol", "EURUSD",
        "--start", "2024-01-09", "--end", "2024-01-20", "--root", str(tmp_path),
    )  # fmt: skip

    assert code == 0
    out = capsys.readouterr().out
    assert "end moved to 2024-01-09" in out
    assert "1 empty" in out


def test_fetch_with_nothing_before_today_does_nothing(
    tmp_path: Path, server: dict[str, bytes | int], capsys: pytest.CaptureFixture[str]
) -> None:
    code = run(
        "data", "fetch", "--symbol", "EURUSD",
        "--start", "2024-06-01", "--end", "2024-06-05", "--root", str(tmp_path),
    )  # fmt: skip
    assert code == 1
    assert "nothing to fetch" in capsys.readouterr().err


def test_unknown_symbols_are_refused(tmp_path: Path) -> None:
    with pytest.raises(SystemExit):
        run("data", "status", "--symbol", "XXXYYY", "--root", str(tmp_path))


HISTDATA = (
    "20240102 000000;1.10372;1.10380;1.10360;1.10375;0\n"
    "20240102 000100;1.10375;1.10390;1.10370;1.10385;0\n"
)


def test_import_csv_stores_the_files_with_a_default_one_pip_spread(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    csv = tmp_path / "DAT_ASCII_EURUSD_M1_202401.csv"
    csv.write_text(HISTDATA)

    code = run(
        "data", "import-csv", str(csv), "--symbol", "EURUSD", "--format", "histdata",
        "--root", str(tmp_path),
    )  # fmt: skip

    assert code == 0
    captured = capsys.readouterr()
    assert "1 fetched" in captured.out
    warning = captured.err
    assert "warning" in warning
    assert "assumed spread of 0.0001" in warning
    assert "not real" in warning
    store = ParquetBarStore(tmp_path)
    bars = store.read("EURUSD", "M1")
    assert str(bars.index[0]) == "2024-01-02 05:00:00+00:00"
    assert bars["ask_open"].iloc[0] == pytest.approx(1.10382)
    assert store.sources("EURUSD") == {"csv with assumed spread"}


def test_import_csv_with_ask_prices_gives_no_warning_and_records_csv(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    csv = tmp_path / "g.csv"
    csv.write_text(
        "time,bid_open,bid_high,bid_low,bid_close,ask_open,ask_high,ask_low,ask_close\n"
        "2024-01-02 10:00,1.1,1.2,1.0,1.15,1.11,1.21,1.01,1.16\n"
    )

    code = run(
        "data", "import-csv", str(csv), "--symbol", "EURUSD", "--format", "generic",
        "--root", str(tmp_path),
    )  # fmt: skip

    assert code == 0
    assert "warning" not in capsys.readouterr().err
    assert ParquetBarStore(tmp_path).sources("EURUSD") == {"csv"}


def test_import_csv_takes_an_offset_and_a_spread(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    csv = tmp_path / "g.csv"
    csv.write_text("time,bid_open,bid_high,bid_low,bid_close\n2024-01-02 10:00,1.1,1.2,1.0,1.1\n")

    code = run(
        "data", "import-csv", str(csv), "--symbol", "EURUSD", "--format", "generic",
        "--utc-offset-hours", "2", "--spread", "0.0003", "--root", str(tmp_path),
    )  # fmt: skip

    assert code == 0
    bars = ParquetBarStore(tmp_path).read("EURUSD", "M1")
    assert str(bars.index[0]) == "2024-01-02 08:00:00+00:00"
    assert bars["ask_close"].iloc[0] == pytest.approx(1.1003)


def test_import_csv_reports_a_bad_file(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    csv = tmp_path / "broken.csv"
    csv.write_text("20240102 000000;1.10372;1.10300;1.10360;1.10375;0\n")

    code = run(
        "data", "import-csv", str(csv), "--symbol", "EURUSD", "--format", "histdata",
        "--root", str(tmp_path),
    )  # fmt: skip

    assert code == 1
    assert "broken.csv" in capsys.readouterr().err


def test_status_shows_range_and_counts_per_timeframe(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    csv = tmp_path / "a.csv"
    csv.write_text(HISTDATA)
    run(
        "data", "import-csv", str(csv), "--symbol", "EURUSD", "--format", "histdata",
        "--root", str(tmp_path),
    )  # fmt: skip
    capsys.readouterr()

    assert run("data", "status", "--symbol", "EURUSD", "--root", str(tmp_path)) == 0

    lines = capsys.readouterr().out.splitlines()
    assert any(line.split()[:2] == ["M1", "2"] for line in lines)
    assert any(line.split()[:2] == ["D1", "1"] for line in lines)
    assert any("2024-01-02 05:00" in line and "2024-01-02 05:01" in line for line in lines)
    assert "sources: csv with assumed spread" in lines


def test_status_with_nothing_stored(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert run("data", "status", "--symbol", "EURUSD", "--root", str(tmp_path)) == 0
    assert "no bars stored for EURUSD" in capsys.readouterr().out


def write_histdata(path: Path, est_start: str, est_end: str, seed: int) -> None:
    """A HistData M1 file with bid bars for every EST minute in [est_start, est_end)."""
    times = pd.date_range(est_start, est_end, freq="1min", inclusive="left")
    bars = random_walk_bars(len(times), seed=seed, freq="1min")
    rows = zip(times, bars.bid_open, bars.bid_high, bars.bid_low, bars.bid_close, strict=True)
    path.write_text(
        "".join(
            f"{t:%Y%m%d %H%M%S};{o:.5f};{h:.5f};{lo:.5f};{c:.5f};0\n" for t, o, h, lo, c in rows
        )
    )


def test_importing_consecutive_monthly_files_keeps_the_whole_shared_utc_day(
    tmp_path: Path,
) -> None:
    # In EST (UTC-5) the January file ends at Feb 1 04:59 UTC and the February file starts
    # at Feb 1 05:00 UTC, so both hold part of the UTC day 2024-02-01 (a Thursday).
    jan, feb = (
        tmp_path / "DAT_ASCII_EURUSD_M1_202401.csv",
        tmp_path / "DAT_ASCII_EURUSD_M1_202402.csv",
    )
    write_histdata(jan, "2024-01-30 00:00", "2024-02-01 00:00", seed=1)
    write_histdata(feb, "2024-02-01 00:00", "2024-02-03 00:00", seed=2)

    for csv in (jan, feb):
        code = run(
            "data", "import-csv", str(csv), "--symbol", "EURUSD", "--format", "histdata",
            "--root", str(tmp_path),
        )  # fmt: skip
        assert code == 0

    store = ParquetBarStore(tmp_path)
    m1 = store.read("EURUSD", "M1")
    feb_1 = m1[(m1.index >= "2024-02-01") & (m1.index < "2024-02-02")]
    assert len(feb_1) == 1440
    # Thursday's NY session runs Wednesday 22:00 UTC to Thursday 22:00 UTC.
    session = m1[(m1.index >= "2024-01-31 22:00") & (m1.index < "2024-02-01 22:00")]
    for timeframe in (Timeframe.D1, Timeframe.H4, Timeframe.H1):
        stored = store.read("EURUSD", timeframe)
        expected = resample(session, timeframe)
        pd.testing.assert_frame_equal(stored.loc[expected.index], expected, check_freq=False)
