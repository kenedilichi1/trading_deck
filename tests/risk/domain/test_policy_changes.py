"""Which risk settings the dashboard may change, and which changes raise the risk."""

from typing import Any

import pytest

from desk.risk.domain.policy import RiskPolicy
from desk.risk.domain.policy_changes import (
    FROZEN,
    UnknownOrFrozenSetting,
    apply_changes,
    diff_policies,
)
from tests.risk.risk_fixtures import policy_dict


def changed(**flat: Any) -> RiskPolicy:
    return apply_changes(policy_dict(), {k.replace("__", "."): v for k, v in flat.items()})


def diff(**flat: Any) -> dict[str, bool]:
    after = changed(**flat)
    before = RiskPolicy.model_validate(policy_dict())
    return {c.field: c.increases_risk for c in diff_policies(before, after)}


@pytest.mark.parametrize(
    ("field", "value", "increases"),
    [
        ("per_trade__risk_pct", "0.6", True),
        ("per_trade__risk_pct", "0.4", False),
        ("per_trade__max_risk_pct", "1.5", True),
        ("per_trade__max_risk_pct", "0.9", False),
        ("loss_limits__daily_pct", "2.5", True),
        ("loss_limits__daily_pct", "1.5", False),
        ("loss_limits__weekly_pct", "6", True),
        ("loss_limits__max_drawdown_pct", "11", True),
        ("loss_limits__max_drawdown_pct", "9", False),
        ("exposure__max_risk_per_currency_pct", "2", True),
        ("exposure__max_risk_per_currency_pct", "1", False),
        ("exposure__max_open_trades", 4, True),
        ("exposure__max_open_trades", 2, False),
        ("leverage__max_leverage", "50", True),
        ("leverage__max_leverage", "20", False),
        ("leverage__max_leverage", None, False),
        ("news_blackout__minutes_before", 10, True),
        ("news_blackout__minutes_before", 60, False),
        ("news_blackout__minutes_after", 0, True),
        ("news_blackout__impact", "medium", False),
        ("shock__elevated_size_multiplier", "0.8", True),
        ("shock__elevated_size_multiplier", "0.2", False),
    ],
)
def test_each_change_says_whether_it_raises_the_risk(
    field: str, value: Any, increases: bool
) -> None:
    assert diff(**{field: value}) == {field.replace("__", "."): increases}


def test_setting_a_leverage_cap_where_none_was_set_raises_the_risk() -> None:
    raw = policy_dict()
    del raw["leverage"]
    before = RiskPolicy.model_validate(raw)
    after = apply_changes(raw, {"leverage.max_leverage": "30"})
    (change,) = diff_policies(before, after)
    assert change.field == "leverage.max_leverage" and change.increases_risk
    assert change.old is None and change.new == "30"


def test_a_higher_blackout_impact_threshold_blacklists_fewer_events() -> None:
    raw = policy_dict()
    raw["news_blackout"]["impact"] = "low"
    before = RiskPolicy.model_validate(raw)
    after = apply_changes(raw, {"news_blackout.impact": "high"})
    (change,) = diff_policies(before, after)
    assert change.increases_risk


def test_pairs_added_raise_the_risk_and_pairs_removed_do_not() -> None:
    raw = policy_dict()
    raw["allowed_pairs"] = ["EURUSD", "GBPUSD"]
    before = RiskPolicy.model_validate(raw)

    def pairs(*new: str) -> dict[str, bool]:
        after = apply_changes(raw, {"allowed_pairs": list(new)})
        return {c.field: c.increases_risk for c in diff_policies(before, after)}

    assert pairs("EURUSD", "GBPUSD", "AUDUSD") == {"allowed_pairs": True}
    assert pairs("EURUSD") == {"allowed_pairs": False}
    assert pairs("GBPUSD", "EURUSD") == {}  # reordered only


def test_a_change_to_the_same_value_is_not_a_change() -> None:
    assert diff(per_trade__risk_pct="0.50", exposure__max_open_trades=3) == {}


def test_one_increase_among_decreases_marks_only_that_field() -> None:
    result = diff(per_trade__risk_pct="0.3", exposure__max_open_trades=5)
    assert result == {"per_trade.risk_pct": False, "exposure.max_open_trades": True}


@pytest.mark.parametrize("field", sorted(FROZEN))
def test_frozen_settings_are_refused(field: str) -> None:
    with pytest.raises(UnknownOrFrozenSetting, match="cannot be changed"):
        apply_changes(policy_dict(), {field: "x"})


@pytest.mark.parametrize("field", ["per_trade", "nonsense", "per_trade.nope", "leverage"])
def test_unknown_or_section_level_settings_are_refused(field: str) -> None:
    with pytest.raises(UnknownOrFrozenSetting):
        apply_changes(policy_dict(), {field: 1})


def test_an_invalid_value_fails_the_policy_validation() -> None:
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        changed(per_trade__risk_pct="2")  # above max_risk_pct
    with pytest.raises(ValidationError):
        changed(allowed_pairs=["EURUSD", "USDCAD"])
