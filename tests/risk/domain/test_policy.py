from decimal import Decimal
from typing import Any

import pytest
import yaml
from pydantic import ValidationError

from desk.risk.domain.policy import RiskPolicy
from desk.risk.infrastructure.policy_file import RISK_POLICY_PATH


def raw_policy() -> dict[str, Any]:
    with RISK_POLICY_PATH.open() as f:
        data: dict[str, Any] = yaml.safe_load(f)
    return data


def test_percentages_are_exact_decimals() -> None:
    raw = raw_policy()
    policy = RiskPolicy.model_validate(raw)
    assert policy.per_trade.risk_pct == Decimal(str(raw["per_trade"]["risk_pct"]))
    assert isinstance(policy.per_trade.risk_pct, Decimal)
    assert isinstance(policy.shock.elevated_size_multiplier, Decimal)


@pytest.mark.parametrize(
    ("section", "key", "value"),
    [
        ("per_trade", "risk_pct", 2.0),  # above max_risk_pct
        ("per_trade", "require_stop_loss", False),
        ("loss_limits", "daily_pct", 6.0),  # above weekly
        ("shock", "elevated_size_multiplier", 1.5),  # would enlarge size
        ("exposure", "max_risk_per_currency_pct", 0.1),  # below one trade
        ("per_trade", "risk_pct", "NaN"),
    ],
)
def test_unsafe_values_are_rejected(section: str, key: str, value: object) -> None:
    raw = raw_policy()
    raw[section][key] = value
    with pytest.raises(ValidationError):
        RiskPolicy.model_validate(raw)


@pytest.mark.parametrize(
    "pairs",
    [["EURUDS"], ["eurusd"], ["XAUUSD"], ["BTCUSDT"], ["ETHUSDT"], ["BTCUSDT_SPOT"], []],
)
def test_unknown_pairs_are_rejected(pairs: list[str]) -> None:
    raw = raw_policy()
    raw["allowed_pairs"] = pairs
    with pytest.raises(ValidationError):
        RiskPolicy.model_validate(raw)


def test_unknown_key_is_rejected() -> None:
    raw = raw_policy()
    raw["per_trade"]["risk_pctt"] = 0.5
    with pytest.raises(ValidationError):
        RiskPolicy.model_validate(raw)


def test_leverage_cap_is_unset_until_the_owner_adds_it() -> None:
    raw = raw_policy()
    raw.pop("leverage", None)
    assert RiskPolicy.model_validate(raw).leverage.max_leverage is None


def test_leverage_cap_when_set_is_an_exact_decimal() -> None:
    raw = raw_policy()
    raw["leverage"] = {"max_leverage": 30}
    assert RiskPolicy.model_validate(raw).leverage.max_leverage == Decimal(30)


@pytest.mark.parametrize("value", [0, -5, 501, "NaN"])
def test_unsafe_leverage_caps_are_rejected(value: object) -> None:
    raw = raw_policy()
    raw["leverage"] = {"max_leverage": value}
    with pytest.raises(ValidationError):
        RiskPolicy.model_validate(raw)
