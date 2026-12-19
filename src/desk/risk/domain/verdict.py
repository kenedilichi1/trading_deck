from typing import Self

from pydantic import Field, model_validator

from desk.shared.domain.record import Record


class RiskVerdict(Record):
    approved: bool
    units: int = Field(ge=0)
    reasons: tuple[str, ...] = ()

    @model_validator(mode="after")
    def _approval_matches_units(self) -> Self:
        if self.approved != (self.units > 0):
            raise ValueError("approved verdicts need units > 0; rejections need units == 0")
        return self
