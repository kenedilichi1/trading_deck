"""Read models of the risk context for the dashboard: the policy summary and the kill switch."""

from pathlib import Path

from desk.risk.domain.policy import RiskPolicy
from desk.risk.infrastructure.kill_switch import flag_engaged
from desk.shared.domain.record import Record


class PolicySummary(Record):
    account_mode: str
    allowed_pairs: list[str]
    risk_pct: str
    max_risk_pct: str
    daily_pct: str
    weekly_pct: str
    max_drawdown_pct: str
    max_risk_per_currency_pct: str
    max_open_trades: int
    max_leverage: str | None  # None until the owner sets it
    leverage_set: bool  # False: the risk manager refuses every trade


class KillSwitchState(Record):
    engaged: bool
    reason: str | None  # the text in the flag file: when and why it was engaged


def summarise_policy(policy: RiskPolicy) -> PolicySummary:
    cap = policy.leverage.max_leverage
    return PolicySummary(
        account_mode=policy.account_mode,
        allowed_pairs=list(policy.allowed_pairs),
        risk_pct=str(policy.per_trade.risk_pct),
        max_risk_pct=str(policy.per_trade.max_risk_pct),
        daily_pct=str(policy.loss_limits.daily_pct),
        weekly_pct=str(policy.loss_limits.weekly_pct),
        max_drawdown_pct=str(policy.loss_limits.max_drawdown_pct),
        max_risk_per_currency_pct=str(policy.exposure.max_risk_per_currency_pct),
        max_open_trades=policy.exposure.max_open_trades,
        max_leverage=None if cap is None else str(cap),
        leverage_set=cap is not None,
    )


def kill_switch_state(flag: Path) -> KillSwitchState:
    """Engaged if anything is at the flag path (the same rule the risk manager uses)."""
    if not flag_engaged(flag):
        return KillSwitchState(engaged=False, reason=None)
    try:
        text = flag.read_text(errors="replace").strip()
    except OSError:
        text = ""
    return KillSwitchState(engaged=True, reason=text or None)
