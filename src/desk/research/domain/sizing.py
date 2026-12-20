"""Quote-to-account conversion for the engine's float P&L.

Position sizing itself is `risk.domain.sizing.size_position` (Decimal), the risk manager's
formula; the engine converts at its boundary and keeps no second copy.
"""

from collections.abc import Callable
from decimal import Decimal

from desk.market_data.domain.instrument import Instrument
from desk.risk.domain.sizing import quote_to_account_rate


def quote_to_account(instrument: Instrument, account_currency: str) -> Callable[[float], float]:
    """Returns rate(price): account currency per unit of quote currency at that pair price,
    from the risk domain's rate. Raises risk.domain.sizing.UnsupportedConversion at once for
    a cross pair (neither side is the account currency)."""
    quote_to_account_rate(instrument, account_currency, Decimal(1))  # refuse crosses up front

    def rate(price: float) -> float:
        return float(quote_to_account_rate(instrument, account_currency, Decimal(repr(price))))

    return rate
