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
