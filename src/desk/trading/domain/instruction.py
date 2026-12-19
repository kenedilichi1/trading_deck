from typing import Self

from pydantic import model_validator

from desk.shared.domain.primitives import Price
from desk.shared.domain.record import Record


class PositionInstruction(Record):
    """What the desk wants done with an open position. The stop can only tighten."""

    close: bool = False
    close_reason: str | None = None
    stop: Price | None = None
    target: Price | None = None

    @model_validator(mode="after")
    def _close_has_a_reason(self) -> Self:
        if self.close and not self.close_reason:
            raise ValueError("closing a position needs a close_reason")
        return self
