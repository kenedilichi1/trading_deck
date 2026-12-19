import pytest

from desk.research.domain.config import BacktestConfig, CostModel


def test_config_defaults_match_the_design() -> None:
    config = BacktestConfig()
    assert config.start_equity == 10_000
    assert config.risk_pct == 0.5
    assert config.account_currency == "USD"
    assert config.costs == CostModel(commission_per_lot=3.5, slippage_pips=0.2)
    assert config.max_leverage == 30  # the FCA/CySEC/ASIC retail cap on majors
    assert config.min_stop_pips == 1.0


@pytest.mark.parametrize(
    "bad",
    [
        {"start_equity": 0},
        {"risk_pct": 0},
        {"risk_pct": 100.5},
        {"risk_pct": float("nan")},
        {"start_equity": "inf"},
        {"max_leverage": 0},
        {"max_leverage": float("inf")},
        {"min_stop_pips": -0.1},
    ],
)
def test_config_rejects_bad_values(bad: dict[str, object]) -> None:
    with pytest.raises(ValueError):
        BacktestConfig.model_validate(bad)


def test_costs_reject_negative_values() -> None:
    with pytest.raises(ValueError):
        CostModel(slippage_pips=-0.1)
    with pytest.raises(ValueError):
        CostModel(commission_per_lot=-1)
