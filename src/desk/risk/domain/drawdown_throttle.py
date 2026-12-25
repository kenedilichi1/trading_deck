"""Pure drawdown throttling: gradually reduces size inside drawdown bands (Rule 4).

Never enlarges size: every returned multiplier is strictly in [0, 1].
"""

from collections.abc import Sequence
from decimal import Decimal

from pydantic import Field

from desk.shared.domain.record import Record


class DrawdownBand(Record):
    min_drawdown_pct: Decimal = Field(ge=Decimal("0"))
    multiplier: Decimal = Field(ge=Decimal("0"), le=Decimal("1"))


class ThrottleDecision(Record):
    drawdown_pct: Decimal
    multiplier: Decimal = Field(ge=Decimal("0"), le=Decimal("1"))
    band_label: str


DEFAULT_THROTTLE_BANDS: tuple[DrawdownBand, ...] = (
    DrawdownBand(min_drawdown_pct=Decimal("5"), multiplier=Decimal("0.50")),
    DrawdownBand(min_drawdown_pct=Decimal("8"), multiplier=Decimal("0.25")),
)


def drawdown_throttle(
    drawdown_pct: Decimal,
    *,
    bands: Sequence[DrawdownBand] = DEFAULT_THROTTLE_BANDS,
    hard_stop_pct: Decimal | None = Decimal("10"),
) -> ThrottleDecision:
    """Return a size multiplier in [0, 1] for the given positive drawdown percentage.

    Bands are evaluated from highest `min_drawdown_pct` downward so the tightest active
    limit wins. Drawdown <= 0 returns 1.00. Drawdown >= hard_stop_pct returns 0.00.
    """
    dd = max(Decimal("0"), drawdown_pct)
    if hard_stop_pct is not None and dd >= hard_stop_pct:
        return ThrottleDecision(
            drawdown_pct=dd,
            multiplier=Decimal("0"),
            band_label=f"hard_stop (>={hard_stop_pct}% DD)",
        )
    for band in sorted(bands, key=lambda b: b.min_drawdown_pct, reverse=True):
        if dd >= band.min_drawdown_pct:
            return ThrottleDecision(
                drawdown_pct=dd,
                multiplier=band.multiplier,
                band_label=f"throttle (>={band.min_drawdown_pct}% DD -> {band.multiplier}x)",
            )
    return ThrottleDecision(
        drawdown_pct=dd,
        multiplier=Decimal("1"),
        band_label="normal",
    )
