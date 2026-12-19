"""Builders for risk tests. The policy is fixed here, not read from config/risk.yaml, so the
owner can change the real limits without breaking the tests."""

from datetime import datetime
from decimal import Decimal
from typing import Any

from desk.risk.domain.policy import RiskPolicy
from desk.shared.domain.money import Money
from desk.trading.domain.account import AccountState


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
