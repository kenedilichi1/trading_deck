"""Money: an exact amount in one currency. Mixing currencies is an error, never a silent bug."""

from decimal import ROUND_HALF_EVEN, Decimal
from typing import Annotated, Self

from pydantic import Field, StringConstraints

from desk.shared.domain.record import Record

Currency = Annotated[str, StringConstraints(pattern=r"^[A-Z]{3,5}$")]

_MINOR_UNITS = {"JPY": 0}  # ISO 4217 exponent; 2 for every other currency we trade


class CurrencyMismatch(ValueError):
    pass


class Money(Record):
    amount: Annotated[Decimal, Field(allow_inf_nan=False)]
    currency: Currency

    @classmethod
    def zero(cls, currency: str) -> Self:
        return cls(amount=Decimal(0), currency=currency)

    def rounded(self) -> Self:
        """Round to the currency's minor unit (cents), half-to-even like broker statements."""
        exponent = Decimal(1).scaleb(-_MINOR_UNITS.get(self.currency, 2))
        return self._with(self.amount.quantize(exponent, rounding=ROUND_HALF_EVEN))

    def converted(self, currency: str, *, rate: Decimal) -> "Money":
        """Convert at an explicit rate: 1 unit of self.currency = rate units of currency."""
        if rate <= 0:
            raise ValueError(f"conversion rate must be positive, got {rate}")
        return Money(amount=self.amount * rate, currency=currency)

    def is_negative(self) -> bool:
        return self.amount < 0

    def __add__(self, other: "Money") -> Self:
        return self._with(self.amount + self._same(other).amount)

    def __radd__(self, other: object) -> Self:
        if other == 0:  # lets sum() start from the int 0
            return self
        return NotImplemented

    def __sub__(self, other: "Money") -> Self:
        return self._with(self.amount - self._same(other).amount)

    def __neg__(self) -> Self:
        return self._with(-self.amount)

    def __mul__(self, factor: Decimal | int) -> Self:
        return self._with(self.amount * factor)

    def __lt__(self, other: "Money") -> bool:
        return self.amount < self._same(other).amount

    def __le__(self, other: "Money") -> bool:
        return self.amount <= self._same(other).amount

    def __gt__(self, other: "Money") -> bool:
        return self.amount > self._same(other).amount

    def __ge__(self, other: "Money") -> bool:
        return self.amount >= self._same(other).amount

    def __str__(self) -> str:
        return f"{self.amount} {self.currency}"

    def _same(self, other: "Money") -> "Money":
        if other.currency != self.currency:
            raise CurrencyMismatch(f"cannot combine {self.currency} with {other.currency}")
        return other

    def _with(self, amount: Decimal) -> Self:
        return type(self)(amount=amount, currency=self.currency)
