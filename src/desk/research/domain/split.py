"""Chronological warm-up, training, and locked-test date split for backtesting."""

from datetime import date
from typing import Self

from pydantic import model_validator

from desk.shared.domain.record import Record


class ResearchSplit(Record):
    """Anti-overfitting date boundaries. All dates are inclusive UTC calendar dates."""

    data_start: date
    train_start: date
    train_end: date
    locked_test_start: date
    locked_test_end: date

    @model_validator(mode="after")
    def _ordered(self) -> Self:
        if self.data_start > self.train_start:
            raise ValueError("data_start must be on or before train_start")
        if self.train_start > self.train_end:
            raise ValueError("train_start must be on or before train_end")
        if self.train_end >= self.locked_test_start:
            raise ValueError("train_end must be strictly before locked_test_start")
        if self.locked_test_start > self.locked_test_end:
            raise ValueError("locked_test_start must be on or before locked_test_end")
        return self

    def touches_locked_test(self, first: date, last: date) -> bool:
        """True when [first, last] overlaps [locked_test_start, locked_test_end]."""
        return first <= self.locked_test_end and last >= self.locked_test_start

    def locked_test_warning(self, first: date, last: date) -> str | None:
        if not self.touches_locked_test(first, last):
            return None
        return (
            f"includes locked test period ({self.locked_test_start} to {self.locked_test_end}):"
            " do not tune parameters on these results"
        )
