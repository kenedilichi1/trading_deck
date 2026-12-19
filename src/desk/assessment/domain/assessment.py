from decimal import Decimal
from typing import Self

from pydantic import Field, model_validator

from desk.shared.domain.record import Record


class Reason(Record):
    source: str  # e.g. "confluence.rate_diff", "counter.news_due"
    score: float = Field(allow_inf_nan=False)
    text: str


class Assessment(Record):
    """The desk head's view of a signal. It can only shrink a trade: multiplier in [0, 1]."""

    size_multiplier: Decimal = Field(ge=0, le=1, allow_inf_nan=False)
    bull_case: tuple[Reason, ...] = ()
    bear_case: tuple[Reason, ...] = ()
    vetoes: tuple[Reason, ...] = ()

    @model_validator(mode="after")
    def _veto_means_skip(self) -> Self:
        if self.vetoes and self.size_multiplier != 0:
            raise ValueError("a vetoed signal must have size_multiplier 0")
        return self
