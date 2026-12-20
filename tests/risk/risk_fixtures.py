"""Builders for risk tests. The policy is fixed here, not read from config/risk.yaml, so the
owner can change the real limits without breaking the tests."""

from datetime import datetime
from decimal import Decimal
from typing import Any

from desk.risk.domain.policy import RiskPolicy
from desk.shared.domain.money import Money
from desk.trading.domain.account import AccountState

# A copy of the owner's risk file, with its comments, for the editing tests.
RISK_YAML = """\
# OWNER-ONLY FILE. Build agents must never edit it.
# The risk manager reads these limits and nothing upstream can override them.

account_mode: demo          # demo | live. Only the owner switches to live.

allowed_pairs:              # add a pair only after the current set holds up on demo
  - EURUSD

per_trade:
  risk_pct: 0.5             # % of account equity risked per trade
  max_risk_pct: 1.0         # hard ceiling per trade
  require_stop_loss: true   # cannot be turned off

loss_limits:
  daily_pct: 2.0            # stop trading for the day
  weekly_pct: 5.0           # stop trading for the week
  max_drawdown_pct: 10.0    # from equity peak; triggers the kill switch

exposure:
  max_risk_per_currency_pct: 1.5   # OWNER-TODO: total open risk on any one currency
  max_open_trades: 3               # OWNER-TODO

news_blackout:
  impact: high                     # releases at or above this impact
  minutes_before: 30               # OWNER-TODO
  minutes_after: 30                # OWNER-TODO

shock:
  severe_blocks_new_trades: true   # severe alert: no new trades on that currency
  elevated_size_multiplier: 0.5    # elevated alert: halve size

kill_switch:
  flag_file: runtime/KILL          # if this file exists, the desk opens nothing new
"""


def policy_dict() -> dict[str, Any]:
    return {
        "account_mode": "demo",
        "allowed_pairs": ["EURUSD", "GBPUSD", "AUDUSD", "USDJPY"],
        "per_trade": {"risk_pct": "0.5", "max_risk_pct": "1.0", "require_stop_loss": True},
        "loss_limits": {"daily_pct": "2", "weekly_pct": "5", "max_drawdown_pct": "10"},
        "exposure": {"max_risk_per_currency_pct": "1.5", "max_open_trades": 3},
        "news_blackout": {"impact": "high", "minutes_before": 30, "minutes_after": 30},
        "shock": {"severe_blocks_new_trades": True, "elevated_size_multiplier": "0.5"},
        "kill_switch": {"flag_file": "runtime/KILL"},
        "leverage": {"max_leverage": "30"},
    }


def policy(**sections: Any) -> RiskPolicy:
    """The test policy; each keyword replaces (or, with None, removes) one section."""
    raw = policy_dict()
    for key, value in sections.items():
        if value is None:
            raw.pop(key)
        else:
            raw[key] = value
    return RiskPolicy.model_validate(raw)


def usd(amount: str | int) -> Money:
    return Money(amount=Decimal(amount), currency="USD")


def account(
    equity: str | int = 10_000, *, balance: str | int | None = None, account_id: str = "paper-1"
) -> AccountState:
    return AccountState(
        account_id=account_id,
        balance=usd(balance if balance is not None else equity),
        equity=usd(equity),
        time=None,
    )


def utc(text: str) -> datetime:
    """A UTC instant from 'YYYY-MM-DD HH:MM'."""
    return datetime.fromisoformat(text + "+00:00")
