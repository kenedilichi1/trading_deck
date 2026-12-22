from datetime import date

import pytest
from pydantic import ValidationError

from desk.research.domain.split import ResearchSplit


def make_split(**overrides: date) -> ResearchSplit:
    defaults: dict[str, date] = {
        "data_start": date(2015, 1, 1),
        "train_start": date(2016, 1, 1),
        "train_end": date(2023, 12, 31),
        "locked_test_start": date(2024, 1, 1),
        "locked_test_end": date(2025, 12, 31),
    }
    return ResearchSplit(**(defaults | overrides))


def test_valid_split_and_overlap_checks() -> None:
    split = make_split()
    assert not split.touches_locked_test(date(2016, 1, 1), date(2023, 12, 31))
    assert split.locked_test_warning(date(2016, 1, 1), date(2023, 12, 31)) is None

    assert split.touches_locked_test(date(2023, 6, 1), date(2024, 1, 1))
    assert split.touches_locked_test(date(2024, 6, 1), date(2024, 12, 31))
    assert split.touches_locked_test(date(2025, 12, 31), date(2026, 3, 1))
    assert not split.touches_locked_test(date(2026, 1, 1), date(2026, 6, 1))

    warning = split.locked_test_warning(date(2023, 6, 1), date(2024, 6, 1))
    assert warning is not None
    assert "locked test" in warning and "2024-01-01" in warning and "2025-12-31" in warning


@pytest.mark.parametrize(
    "overrides",
    [
        {"data_start": date(2017, 1, 1)},  # after train_start
        {"train_end": date(2015, 12, 31)},  # before train_start
        {"locked_test_start": date(2023, 12, 31)},  # overlaps train_end
        {"locked_test_end": date(2023, 12, 31)},  # before locked_test_start
    ],
)
def test_invalid_date_order_is_rejected(overrides: dict[str, date]) -> None:
    with pytest.raises(ValidationError):
        make_split(**overrides)
