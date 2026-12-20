"""Changing the owner's risk limits from the dashboard: which settings may change, what a
change does to the policy, and which changes raise the risk.

Changes are a flat mapping of dotted setting paths to new values, applied to the raw policy
mapping and validated by `RiskPolicy`, so every rule of the policy still holds. Pure: reading
and writing the file is the infrastructure's job.
"""

import copy
from collections.abc import Mapping
from decimal import Decimal
from typing import Any, Final

from pydantic import BaseModel

from desk.risk.domain.policy import RiskPolicy

# Never changed from the dashboard, with the reason shown to the owner.
FROZEN: Final[Mapping[str, str]] = {
    "account_mode": "Live trading: edit config/risk.yaml by hand",
    "kill_switch.flag_file": "The kill-switch flag path: edit config/risk.yaml by hand",
    "per_trade.require_stop_loss": "Every order has a stop-loss: this cannot be turned off",
    "shock.severe_blocks_new_trades": "A severe shock always blocks new trades",
}

# Setting path -> label. Everything else is unknown.
EDITABLE: Final[Mapping[str, str]] = {
    "allowed_pairs": "Allowed pairs",
    "per_trade.risk_pct": "Risk per trade (%)",
    "per_trade.max_risk_pct": "Maximum risk per trade (%)",
    "loss_limits.daily_pct": "Daily loss limit (%)",
    "loss_limits.weekly_pct": "Weekly loss limit (%)",
    "loss_limits.max_drawdown_pct": "Maximum drawdown (%)",
    "exposure.max_risk_per_currency_pct": "Open risk per currency (%)",
    "exposure.max_open_trades": "Maximum open trades",
    "news_blackout.impact": "News blackout impact threshold",
    "news_blackout.minutes_before": "News blackout, minutes before",
    "news_blackout.minutes_after": "News blackout, minutes after",
    "shock.elevated_size_multiplier": "Size multiplier on an elevated shock",
    "leverage.max_leverage": "Leverage cap",
}

# Raising any of these raises the risk.
_HIGHER_IS_RISKIER: Final = frozenset(
    {
        "per_trade.risk_pct",
        "per_trade.max_risk_pct",
        "loss_limits.daily_pct",
        "loss_limits.weekly_pct",
        "loss_limits.max_drawdown_pct",
        "exposure.max_risk_per_currency_pct",
        "exposure.max_open_trades",
        "shock.elevated_size_multiplier",
        "leverage.max_leverage",
    }
)
# Lowering any of these raises the risk (a shorter blackout).
_LOWER_IS_RISKIER: Final = frozenset(
    {"news_blackout.minutes_before", "news_blackout.minutes_after"}
)
_IMPACT_RANK: Final = {"low": 0, "medium": 1, "high": 2}  # blackout covers this impact and above


class UnknownOrFrozenSetting(ValueError):
    pass


class PolicyChange(BaseModel):
    field: str
    label: str
    old: str | int | list[str] | None
    new: str | int | list[str] | None
    increases_risk: bool


def apply_changes(raw: Mapping[str, Any], changes: Mapping[str, Any]) -> RiskPolicy:
    """The policy `raw` becomes under `changes`. Raises UnknownOrFrozenSetting for a setting
    that is frozen or unknown, and pydantic's ValidationError if the result is not a valid
    policy."""
    updated: dict[str, Any] = copy.deepcopy(dict(raw))
    for path, value in changes.items():
        if path in FROZEN:
            raise UnknownOrFrozenSetting(f"{path} cannot be changed here: {FROZEN[path]}")
        if path not in EDITABLE:
            raise UnknownOrFrozenSetting(f"{path} is not a setting that can be changed")
        *parents, leaf = path.split(".")
        section = updated
        for name in parents:
            section = section.setdefault(name, {})
        section[leaf] = value
    return RiskPolicy.model_validate(updated)


def setting_value(policy: RiskPolicy, path: str) -> str | int | list[str] | None:
    """A setting as the API shows it: Decimals as strings, pairs as a list."""
    value: Any = policy
    for name in path.split("."):
        value = getattr(value, name)
    if isinstance(value, tuple):
        return list(value)
    if isinstance(value, Decimal):
        return format(value, "f")
    return value  # type: ignore[no-any-return]


def diff_policies(before: RiskPolicy, after: RiskPolicy) -> list[PolicyChange]:
    """The editable settings whose value differs, with whether the change raises the risk."""
    out: list[PolicyChange] = []
    for path, label in EDITABLE.items():
        old, new = _raw(before, path), _raw(after, path)
        if _same(old, new):
            continue
        out.append(
            PolicyChange(
                field=path,
                label=label,
                old=setting_value(before, path),
                new=setting_value(after, path),
                increases_risk=_increases_risk(path, old, new),
            )
        )
    return out


def _raw(policy: RiskPolicy, path: str) -> Any:
    value: Any = policy
    for name in path.split("."):
        value = getattr(value, name)
    return value


def _same(old: Any, new: Any) -> bool:
    if isinstance(old, tuple) and isinstance(new, tuple):
        return set(old) == set(new)
    return bool(old == new)


def _increases_risk(path: str, old: Any, new: Any) -> bool:
    if path == "allowed_pairs":
        return bool(set(new) - set(old))
    if path == "news_blackout.impact":
        return _IMPACT_RANK[new] > _IMPACT_RANK[old]
    if path == "leverage.max_leverage":
        # None means "not set": the risk manager then refuses every trade.
        return new is not None and (old is None or new > old)
    if path in _HIGHER_IS_RISKIER:
        return bool(new > old)
    if path in _LOWER_IS_RISKIER:
        return bool(new < old)
    raise AssertionError(f"no risk direction for {path}")
