"""Backtest settings. Defaults are docs/M1-DESIGN.md's; costs are always on."""

from pydantic import Field

from desk.shared.domain.record import Record


class CostModel(Record):
    # Account currency per side per 100,000 units (one lot).
    commission_per_lot: float = Field(default=3.5, ge=0, allow_inf_nan=False)
    # Applied against us on every market fill: entries, stop exits and market exits.
    slippage_pips: float = Field(default=0.2, ge=0, allow_inf_nan=False)


class BacktestConfig(Record):
    start_equity: float = Field(default=10_000, gt=0, allow_inf_nan=False)
    risk_pct: float = Field(default=0.5, gt=0, le=100, allow_inf_nan=False)  # of equity per trade
    account_currency: str = "USD"
    costs: CostModel = CostModel()
    # Notional (in the account currency) is capped at max_leverage x equity: 30:1 is the
    # FCA/CySEC/ASIC retail cap on major pairs.
    max_leverage: float = Field(default=30, gt=0, allow_inf_nan=False)
    # A stop closer than this to the fill skips the trade (stop_too_close).
    min_stop_pips: float = Field(default=1.0, ge=0, allow_inf_nan=False)
