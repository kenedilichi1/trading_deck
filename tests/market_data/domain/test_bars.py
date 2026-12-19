import numpy as np
import pandas as pd
import pytest

from desk.market_data.domain.bars import BAR_COLUMNS, InvalidBars, empty_bars, validate_bars


def frame(rows: int = 3, **overrides: list[float]) -> pd.DataFrame:
    index = pd.date_range("2026-01-05 08:00", periods=rows, freq="1min", tz="UTC", name="time")
    data = {
        "bid_open": [1.1000] * rows,
        "bid_high": [1.1010] * rows,
        "bid_low": [1.0990] * rows,
        "bid_close": [1.1005] * rows,
        "ask_open": [1.1001] * rows,
        "ask_high": [1.1011] * rows,
        "ask_low": [1.0991] * rows,
        "ask_close": [1.1006] * rows,
        "volume": [10.0] * rows,
    }
    data.update(overrides)
    return pd.DataFrame(data, index=index)


def test_valid_frame_passes_and_columns_are_float64() -> None:
    df = frame(volume=[1, 2, 3])  # ints are coerced
    out = validate_bars(df)
    assert list(out.columns) == list(BAR_COLUMNS)
    assert all(out.dtypes == np.float64)


def test_empty_bars_is_valid() -> None:
    assert len(validate_bars(empty_bars())) == 0


def test_columns_are_put_in_canonical_order() -> None:
    df = frame()[list(reversed(BAR_COLUMNS))]
    assert list(validate_bars(df).columns) == list(BAR_COLUMNS)


@pytest.mark.parametrize(
    "mutate",
    [
        lambda df: df.drop(columns="ask_close"),
        lambda df: df.assign(extra=1.0),
        lambda df: df.tz_convert("Africa/Lagos"),
        lambda df: df.tz_localize(None),
        lambda df: df.iloc[[1, 0, 2]],  # not increasing
        lambda df: pd.concat([df, df.iloc[[2]]]),  # duplicate time
        lambda df: df.rename_axis("ts"),
        lambda df: df.assign(bid_close=[1.1005, np.nan, 1.1005]),
        lambda df: df.assign(bid_high=[1.1004, 1.1010, 1.1010]),  # high below close
        lambda df: df.assign(ask_low=[1.1002, 1.0991, 1.0991]),  # low above open
        lambda df: df.assign(ask_open=[1.0999, 1.1001, 1.1001]),  # ask below bid
        lambda df: df.assign(bid_low=[0.0, 1.0990, 1.0990]),
        lambda df: df.assign(volume=[-1.0, 1.0, 1.0]),
    ],
)
def test_invalid_frames_are_rejected(mutate: object) -> None:
    with pytest.raises(InvalidBars):
        validate_bars(mutate(frame()))  # type: ignore[operator]


def test_validation_does_not_mutate_input() -> None:
    df = frame(volume=[1, 2, 3])
    validate_bars(df)
    assert df["volume"].dtype == np.int64
