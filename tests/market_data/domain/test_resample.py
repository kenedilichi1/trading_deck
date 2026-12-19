import numpy as np
import pandas as pd
import pytest

from desk.market_data.domain.bar import Timeframe
from desk.market_data.domain.bars import InvalidBars, empty_bars, validate_bars
from desk.market_data.domain.resample import resample
from tests.bar_fixtures import random_walk_bars


def minutes(start: str, end: str) -> pd.DatetimeIndex:
    """Every UTC minute in [start, end)."""
    return pd.date_range(start, end, freq="1min", tz="UTC", inclusive="left", name="time")


def m1_at(*ranges: pd.DatetimeIndex, seed: int = 0) -> pd.DataFrame:
    times = ranges[0].append(list(ranges[1:])) if len(ranges) > 1 else ranges[0]
    bars = random_walk_bars(len(times), seed=seed, freq="1min")
    bars.index = pd.DatetimeIndex(times, name="time")
    return validate_bars(bars)


def labels(bars: pd.DataFrame) -> list[str]:
    return [t.strftime("%Y-%m-%d %H:%M") for t in bars.index]


def test_m15_aggregates_bid_and_ask_separately() -> None:
    m1 = m1_at(minutes("2024-01-09 10:00", "2024-01-09 10:30"))
    out = resample(m1, Timeframe.M15)

    assert labels(out) == ["2024-01-09 10:00", "2024-01-09 10:15"]
    first = m1.iloc[:15]
    for side in ("bid", "ask"):
        assert out[f"{side}_open"].iloc[0] == first[f"{side}_open"].iloc[0]
        assert out[f"{side}_high"].iloc[0] == first[f"{side}_high"].max()
        assert out[f"{side}_low"].iloc[0] == first[f"{side}_low"].min()
        assert out[f"{side}_close"].iloc[0] == first[f"{side}_close"].iloc[-1]
    assert out["volume"].iloc[0] == first["volume"].sum()


def test_h1_aligns_to_utc_hours_and_drops_empty_periods() -> None:
    m1 = m1_at(
        minutes("2024-01-09 10:37", "2024-01-09 11:05"),
        minutes("2024-01-09 13:00", "2024-01-09 13:10"),
    )
    out = resample(m1, Timeframe.H1)
    assert labels(out) == ["2024-01-09 10:00", "2024-01-09 11:00", "2024-01-09 13:00"]


def test_output_is_a_valid_bar_frame() -> None:
    m1 = m1_at(minutes("2024-01-09 00:00", "2024-01-10 00:00"))
    for timeframe in Timeframe:
        out = resample(m1, timeframe)
        pd.testing.assert_frame_equal(out, validate_bars(out))
        assert str(pd.DatetimeIndex(out.index).tz) == "UTC"
        assert out.index.name == "time"


def test_empty_input_gives_empty_bars() -> None:
    out = resample(empty_bars(), Timeframe.D1)
    assert out.empty
    pd.testing.assert_frame_equal(out, empty_bars(), check_index_type=False)


def test_invalid_input_is_rejected() -> None:
    m1 = m1_at(minutes("2024-01-09 10:00", "2024-01-09 10:05"))
    m1.loc[m1.index[0], "bid_high"] = 0.5
    with pytest.raises(InvalidBars):
        resample(m1, Timeframe.H1)


def test_d1_opens_at_22_utc_in_winter() -> None:
    m1 = m1_at(minutes("2024-01-09 21:00", "2024-01-09 23:00"))
    out = resample(m1, Timeframe.D1)
    assert labels(out) == ["2024-01-08 22:00", "2024-01-09 22:00"]
    assert out["volume"].tolist() == [60 * 100.0, 60 * 100.0]


def test_d1_opens_at_21_utc_in_summer() -> None:
    m1 = m1_at(minutes("2024-07-09 20:00", "2024-07-09 22:00"))
    out = resample(m1, Timeframe.D1)
    assert labels(out) == ["2024-07-08 21:00", "2024-07-09 21:00"]


def test_a_full_week_gives_five_d1_bars_and_thirty_h4_bars() -> None:
    # Sunday 17:00 New York (22:00 UTC in winter) to Friday 17:00 New York.
    m1 = m1_at(minutes("2024-01-07 22:00", "2024-01-12 22:00"))

    d1 = resample(m1, Timeframe.D1)
    assert labels(d1) == [f"2024-01-{d:02d} 22:00" for d in range(7, 12)]
    assert (d1["volume"] == 1440 * 100.0).all()

    h4 = resample(m1, Timeframe.H4)
    assert len(h4) == 30
    assert sorted({t.hour for t in h4.index}) == [2, 6, 10, 14, 18, 22]


def test_weekend_gap_makes_no_bars() -> None:
    m1 = m1_at(
        minutes("2024-01-12 20:00", "2024-01-12 22:00"),  # Friday close at 22:00 UTC
        minutes("2024-01-14 22:00", "2024-01-15 00:00"),  # Sunday open
    )
    assert labels(resample(m1, Timeframe.D1)) == ["2024-01-11 22:00", "2024-01-14 22:00"]
    assert labels(resample(m1, Timeframe.H4)) == [
        "2024-01-12 18:00",
        "2024-01-14 22:00",
    ]


def test_march_dst_change_moves_the_close_from_22_to_21_utc() -> None:
    # New York switches to EDT on Sunday 2024-03-10, during the weekend.
    m1 = m1_at(
        minutes("2024-03-08 20:00", "2024-03-08 22:00"),  # Friday, still EST
        minutes("2024-03-10 21:00", "2024-03-11 03:00"),  # Sunday open, now EDT
    )
    assert labels(resample(m1, Timeframe.D1)) == ["2024-03-07 22:00", "2024-03-10 21:00"]
    assert labels(resample(m1, Timeframe.H4)) == [
        "2024-03-08 18:00",
        "2024-03-10 21:00",
        "2024-03-11 01:00",
    ]


def test_november_dst_change_moves_the_close_from_21_to_22_utc() -> None:
    # New York returns to EST on Sunday 2024-11-03, during the weekend.
    m1 = m1_at(
        minutes("2024-11-01 19:00", "2024-11-01 21:00"),  # Friday, still EDT
        minutes("2024-11-03 22:00", "2024-11-04 03:00"),  # Sunday open, now EST
    )
    assert labels(resample(m1, Timeframe.D1)) == ["2024-10-31 21:00", "2024-11-03 22:00"]
    assert labels(resample(m1, Timeframe.H4)) == [
        "2024-11-01 17:00",
        "2024-11-03 22:00",
        "2024-11-04 02:00",
    ]


def test_resample_does_not_mutate_its_input() -> None:
    m1 = m1_at(minutes("2024-01-09 10:00", "2024-01-09 11:00"))
    before = m1.copy()
    resample(m1, Timeframe.H4)
    pd.testing.assert_frame_equal(m1, before)
    assert np.isfinite(m1.to_numpy()).all()


def test_minutes_on_a_weekend_trade_date_make_no_derived_bars() -> None:
    # Ticks after Friday 17:00 New York (22:00 UTC in winter) or before Sunday 17:00 New
    # York fall on a Saturday or Sunday FX trade date: no stub D1 bar, no stray H4/H1/M15.
    m1 = m1_at(
        minutes("2024-01-07 21:30", "2024-01-12 22:05"),  # Sunday early ticks .. Friday late
        minutes("2024-01-13 10:00", "2024-01-13 10:05"),  # stray Saturday ticks
    )

    d1 = resample(m1, Timeframe.D1)
    assert labels(d1) == [f"2024-01-{d:02d} 22:00" for d in range(7, 12)]
    for timeframe in (Timeframe.H4, Timeframe.H1, Timeframe.M15):
        out = resample(m1, timeframe)
        assert out.index[0] == pd.Timestamp("2024-01-07 22:00", tz="UTC")
        assert out.index[-1] < pd.Timestamp("2024-01-12 22:00", tz="UTC")


def test_weekend_trade_dates_follow_new_york_dst() -> None:
    # In July New York is UTC-4: the week closes Friday 21:00 UTC and opens Sunday 21:00.
    m1 = m1_at(
        minutes("2024-07-12 20:58", "2024-07-12 21:03"),
        minutes("2024-07-14 20:58", "2024-07-14 21:03"),
    )
    assert labels(resample(m1, Timeframe.M15)) == ["2024-07-12 20:45", "2024-07-14 21:00"]
    assert labels(resample(m1, Timeframe.D1)) == ["2024-07-11 21:00", "2024-07-14 21:00"]
