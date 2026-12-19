from decimal import Decimal
from enum import StrEnum
from typing import Annotated

from pydantic import Field

Price = Annotated[Decimal, Field(gt=0, allow_inf_nan=False)]


class Side(StrEnum):
    BUY = "buy"
    SELL = "sell"

    @property
    def sign(self) -> int:
        return 1 if self is Side.BUY else -1
