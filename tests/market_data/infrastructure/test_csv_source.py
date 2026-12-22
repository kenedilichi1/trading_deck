import zipfile
from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from desk.market_data.application.ports import MinuteBarSource
from desk.market_data.domain.bars import BAR_COLUMNS
from desk.market_data.infrastructure.csv_source import CsvMinuteSource

HISTDATA = """\
20240102 000000;1.10372;1.10380;1.10360;1.10375;0
20240102 000100;1.10375;1.10390;1.10370;1.10385;0
20240102 185900;1.10400;1.10410;1.10395;1.10405;0
20240102 190000;1.10405;1.10420;1.10400;1.10415;0
"""


def write(tmp_path: Path, name: str, text: str) -> Path:
    path = tmp_path / name
    path.write_text(text)
    return path


def utc(text: str) -> pd.Timestamp:
    return pd.Timestamp(text, tz="UTC")


def test_histdata_times_are_eastern_standard_time_by_default(tmp_path: Path) -> None:
    source = CsvMinuteSource(
        [write(tmp_path, "a.csv", HISTDATA)], "EURUSD", csv_format="histdata", spread=0.0002
    )

    bars = source.minute_bars("EURUSD", date(2024, 1, 2))

    assert list(bars.index) == [
        utc("2024-01-02 05:00"),
        utc("2024-01-02 05:01"),
        utc("2024-01-02 23:59"),
    ]
    first = bars.iloc[0]
    assert (first.bid_open, first.bid_high, first.bid_low, first.bid_close) == (
        1.10372,
        1.10380,
        1.10360,
        1.10375,
    )
    assert first.ask_open == pytest.approx(1.10392)
    assert first.ask_high == pytest.approx(1.10400)
    assert first.volume == 0.0
    # 19:00 EST is the next UTC day
    assert list(source.minute_bars("EURUSD", date(2024, 1, 3)).index) == [utc("2024-01-03 00:00")]


GENERIC_WITH_ASK = (
    "time,bid_open,bid_high,bid_low,bid_close,ask_open,ask_high,ask_low,ask_close\n"
    "2024-01-02 10:00,1.1,1.2,1.0,1.15,1.11,1.21,1.01,1.16\n"
)


def test_files_with_ask_prices_are_named_csv(tmp_path: Path) -> None:
    source = CsvMinuteSource(
        [write(tmp_path, "g.csv", GENERIC_WITH_ASK)], "EURUSD", csv_format="generic"
    )
    assert source.name == "csv"
    assert not source.assumed_spread


def test_any_file_without_ask_prices_makes_the_spread_assumed(tmp_path: Path) -> None:
    with_ask = write(tmp_path, "g.csv", GENERIC_WITH_ASK)
    without_ask = write(
        tmp_path, "h.csv", "time,bid_open,bid_high,bid_low,bid_close\n2024-01-03,1,1,1,1\n"
    )
    source = CsvMinuteSource([with_ask, without_ask], "EURUSD", csv_format="generic", spread=0.0001)
    assert source.name == "csv with assumed spread"
    assert source.assumed_spread


def test_the_utc_offset_is_configurable(tmp_path: Path) -> None:
    path = write(tmp_path, "a.csv", HISTDATA)
    source = CsvMinuteSource(
        [path], "EURUSD", csv_format="histdata", utc_offset_hours=2, spread=0.0001
    )
    assert source.minute_bars("EURUSD", date(2024, 1, 1)).index[0] == utc("2024-01-01 22:00")


def test_files_are_merged_in_time_order_and_a_later_file_wins(tmp_path: Path) -> None:
    later = write(tmp_path, "b.csv", "20240102 000100;1.20000;1.20010;1.19990;1.20005;0\n")
    earlier = write(tmp_path, "a.csv", HISTDATA)

    source = CsvMinuteSource([earlier, later], "EURUSD", csv_format="histdata", spread=0.0001)
    bars = source.minute_bars("EURUSD", date(2024, 1, 2))

    assert len(bars) == 3
    assert bars.loc[utc("2024-01-02 05:01"), "bid_open"] == 1.2


def test_generic_csv_with_ask_columns_uses_them(tmp_path: Path) -> None:
    path = write(
        tmp_path,
        "g.csv",
        "time,bid_open,bid_high,bid_low,bid_close,ask_open,ask_high,ask_low,ask_close,volume\n"
        "2024-01-02T10:00:00+02:00,1.1,1.2,1.0,1.15,1.11,1.21,1.01,1.16,7\n",
    )
    source = CsvMinuteSource([path], "EURUSD", csv_format="generic")

    bars = source.minute_bars("EURUSD", date(2024, 1, 2))

    assert list(bars.columns) == list(BAR_COLUMNS)
    assert bars.index[0] == utc("2024-01-02 08:00")
    assert bars.iloc[0].tolist() == [1.1, 1.2, 1.0, 1.15, 1.11, 1.21, 1.01, 1.16, 7.0]


def test_generic_csv_without_ask_adds_the_spread_and_naive_times_use_the_offset(
    tmp_path: Path,
) -> None:
    path = write(
        tmp_path,
        "g.csv",
        "time,bid_open,bid_high,bid_low,bid_close\n2024-01-02 10:00:00,150.1,150.2,150.0,150.15\n",
    )
    source = CsvMinuteSource([path], "USDJPY", csv_format="generic", spread=0.02)

    bars = source.minute_bars("USDJPY", date(2024, 1, 2))

    assert bars.index[0] == utc("2024-01-02 10:00")
    assert bars["ask_close"].iloc[0] == pytest.approx(150.17)
    assert bars["volume"].iloc[0] == 0.0


def test_generic_csv_missing_a_column_names_the_file(tmp_path: Path) -> None:
    path = write(tmp_path, "bad.csv", "time,bid_open,bid_high,bid_low\n2024-01-02,1,1,1\n")
    with pytest.raises(ValueError, match=r"bad\.csv.*bid_close"):
        CsvMinuteSource([path], "EURUSD", csv_format="generic", spread=0.0001)


def test_generic_csv_with_only_some_ask_columns_is_rejected(tmp_path: Path) -> None:
    path = write(
        tmp_path,
        "bad.csv",
        "time,bid_open,bid_high,bid_low,bid_close,ask_open\n2024-01-02,1,1,1,1,1\n",
    )
    with pytest.raises(ValueError, match="ask"):
        CsvMinuteSource([path], "EURUSD", csv_format="generic", spread=0.0001)


def test_no_ask_prices_and_no_spread_is_rejected(tmp_path: Path) -> None:
    path = write(tmp_path, "a.csv", HISTDATA)
    with pytest.raises(ValueError, match="spread"):
        CsvMinuteSource([path], "EURUSD", csv_format="histdata")


def test_inconsistent_bars_name_the_file(tmp_path: Path) -> None:
    path = write(tmp_path, "broken.csv", "20240102 000000;1.10372;1.10300;1.10360;1.10375;0\n")
    with pytest.raises(ValueError, match=r"broken\.csv"):
        CsvMinuteSource([path], "EURUSD", csv_format="histdata", spread=0.0001)


def test_day_range_and_days_without_data(tmp_path: Path) -> None:
    source = CsvMinuteSource(
        [write(tmp_path, "a.csv", HISTDATA)], "EURUSD", csv_format="histdata", spread=0.0001
    )
    assert source.day_range() == (date(2024, 1, 2), date(2024, 1, 3))
    assert source.minute_bars("EURUSD", date(2024, 1, 5)).empty


def test_another_symbol_is_refused(tmp_path: Path) -> None:
    source: MinuteBarSource = CsvMinuteSource(
        [write(tmp_path, "a.csv", HISTDATA)], "EURUSD", csv_format="histdata", spread=0.0001
    )
    with pytest.raises(ValueError, match="GBPUSD"):
        source.minute_bars("GBPUSD", date(2024, 1, 2))


def test_zip_archive_with_histdata_csv_is_loaded_and_non_csv_ignored(tmp_path: Path) -> None:
    archive = tmp_path / "HISTDATA_COM_ASCII_EURUSD_M12024.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("DAT_ASCII_EURUSD_M1_2024.csv", HISTDATA)
        zf.writestr("README.txt", "ignored")
        zf.writestr("__MACOSX/._DAT_ASCII_EURUSD_M1_2024.csv", "ignored")

    source = CsvMinuteSource([archive], "EURUSD", csv_format="histdata", spread=0.0001)

    assert source.day_range() == (date(2024, 1, 2), date(2024, 1, 3))
    assert len(source.minute_bars("EURUSD", date(2024, 1, 2))) == 3
    assert source.assumed_spread is True


def test_directory_expands_csv_and_zip_files_in_sorted_order(tmp_path: Path) -> None:
    folder = tmp_path / "bulk"
    folder.mkdir()
    with zipfile.ZipFile(folder / "01_early.zip", "w") as zf:
        zf.writestr("early.csv", HISTDATA)
    write(folder, "02_late.csv", "20240102 000100;1.20000;1.20010;1.19990;1.20005;0\n")
    write(folder, "notes.txt", "ignored")

    source = CsvMinuteSource([folder], "EURUSD", csv_format="histdata", spread=0.0001)
    bars = source.minute_bars("EURUSD", date(2024, 1, 2))

    assert len(bars) == 3
    assert bars.loc[utc("2024-01-02 05:01"), "bid_open"] == 1.2


def test_zip_without_csv_or_corrupt_zip_raises_value_error(tmp_path: Path) -> None:
    empty_zip = tmp_path / "empty.zip"
    with zipfile.ZipFile(empty_zip, "w") as zf:
        zf.writestr("README.txt", "no csv here")
    with pytest.raises(ValueError, match=r"empty\.zip.*no CSV"):
        CsvMinuteSource([empty_zip], "EURUSD", csv_format="histdata", spread=0.0001)

    broken = tmp_path / "broken.zip"
    broken.write_bytes(b"not a zip")
    with pytest.raises(ValueError, match=r"broken\.zip"):
        CsvMinuteSource([broken], "EURUSD", csv_format="histdata", spread=0.0001)


def test_single_file_with_duplicate_or_unsorted_timestamps_is_normalized(tmp_path: Path) -> None:
    # Real HistData yearly files occasionally contain duplicate or out-of-order minutes.
    path = write(
        tmp_path,
        "2019.csv",
        "20190102 000200;1.14500;1.14520;1.14490;1.14510;0\n"
        "20190102 000100;1.14400;1.14420;1.14390;1.14410;0\n"
        "20190102 000100;1.14450;1.14460;1.14440;1.14455;0\n",
    )
    source = CsvMinuteSource([path], "EURUSD", csv_format="histdata", spread=0.0001)
    bars = source.minute_bars("EURUSD", date(2019, 1, 2))

    assert list(bars.index) == [utc("2019-01-02 05:01"), utc("2019-01-02 05:02")]
    assert bars.loc[utc("2019-01-02 05:01"), "bid_open"] == 1.14450
