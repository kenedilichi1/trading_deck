"""One scripted equity path, two implementations of the loss limits: research's
LossLimitGuard (the backtest) and RiskBook + evaluate (the live loop, with its drawdown
latch). At every mark they must make the same block decision for the same reason.

The paths sit exactly on each threshold (a tie blocks: limits are "at or below"), one cent
either side of it, and across the day, week and DST roll-overs. Times are UTC: the FX trade
date rolls at 17:00 New York, which is 22:00 UTC in winter and 21:00 UTC in summer; the week
rolls at Sunday 17:00 New York."""

from datetime import UTC, datetime
from decimal import Decimal

import pytest

from desk.market_data.domain.quote import Quote
from desk.research.domain.loss_limits import ACCOUNT_ID, LossLimitGuard
from desk.risk.domain.book import RiskBook
from desk.risk.domain.manager import CurrencyEvents, RiskSettings, TradeProposal, evaluate
from desk.risk.domain.policy import RiskPolicy
from desk.shared.domain.money import Money
from desk.shared.domain.primitives import Side
from desk.trading.domain.account import AccountState
from tests.risk.risk_fixtures import policy

EquityPath = list[tuple[str, str]]  # (UTC time "YYYY-MM-DD HH:MM", equity)

# daily 1%, weekly 2%, drawdown 4%
LIMITS = policy(loss_limits={"daily_pct": "1", "weekly_pct": "2", "max_drawdown_pct": "4"})

# Winter: the trade date rolls at 22:00 UTC.
DAILY_TIE: EquityPath = [
    ("2024-01-08 01:00", "10000"),
    ("2024-01-08 02:00", "9900.01"),  # one cent above the floor: allowed
    ("2024-01-08 03:00", "9900"),  # exactly on it: blocked
    ("2024-01-08 04:00", "9900.01"),  # recovered: allowed again
    ("2024-01-08 05:00", "9899.99"),  # blocked
    ("2024-01-08 21:59", "9899.99"),  # still Monday's trade date
    ("2024-01-08 22:00", "9899.99"),  # the roll: this is the new day-start, allowed
    ("2024-01-08 23:00", "9800.99"),  # 9899.99 * 0.99 = 9801.0001: blocked
    ("2024-01-09 00:00", "9801.01"),  # above the floor
]

WEEKLY_TIE: EquityPath = [
    ("2024-01-08 01:00", "10000"),
    ("2024-01-08 12:00", "9950"),
    ("2024-01-08 22:00", "9950"),
    ("2024-01-09 12:00", "9900"),
    ("2024-01-09 22:00", "9900"),
    ("2024-01-10 12:00", "9850"),
    ("2024-01-10 22:00", "9850"),  # day-start 9850: daily floor 9751.5
    ("2024-01-11 01:00", "9800.01"),  # allowed
    ("2024-01-11 02:00", "9800"),  # exactly the weekly floor (2% under 10000): blocked
    ("2024-01-11 03:00", "9800.01"),  # allowed
    ("2024-01-12 12:00", "9790"),  # blocked
    ("2024-01-14 21:59", "9790"),  # the weekend, still the old week
    ("2024-01-14 22:00", "9790"),  # Sunday 17:00 New York: a new week and trade date
    ("2024-01-15 01:00", "9700"),  # allowed: day-start 9790, floor 9692.1
    ("2024-01-15 02:00", "9692.1"),  # exactly the new day's floor: blocked
]

DRAWDOWN_TIE: EquityPath = [
    ("2024-01-08 01:00", "10000"),
    ("2024-01-08 02:00", "10300"),  # the peak: floor 10300 * 0.96 = 9888
    ("2024-01-08 03:00", "9950"),
    ("2024-01-08 22:00", "9950"),  # new day: daily floor 9850.5
    ("2024-01-09 10:00", "9888.01"),  # allowed
    ("2024-01-09 11:00", "9888"),  # exactly the drawdown floor: the kill switch, blocked
    ("2024-01-09 12:00", "10100"),  # recovered, and still blocked: only the owner clears it
    ("2024-01-10 22:00", "10100"),
    ("2024-01-11 12:00", "10300"),
]

# US daylight saving began on Sunday 10 March 2024: 17:00 New York is 22:00 UTC before it
# and 21:00 UTC after.
DST: EquityPath = [
    ("2024-03-08 12:00", "10000"),
    ("2024-03-08 21:59", "9950"),
    ("2024-03-08 22:00", "9950"),  # Friday 17:00 EST: the roll
    ("2024-03-09 22:00", "9950"),  # Saturday 17:00 EST: the roll to Sunday's trade date
    ("2024-03-10 20:59", "9850"),  # 9950 * 0.99 = 9850.5: blocked (daily), the old week
    ("2024-03-10 21:00", "9850"),  # Sunday 17:00 EDT: new day and week, allowed
    ("2024-03-11 20:59", "9751.5"),  # exactly 1% under 9850: blocked
    ("2024-03-11 21:00", "9751.5"),  # 17:00 EDT: the roll, allowed
    ("2024-03-11 22:00", "9751.5"),  # 22:00 UTC is no boundary in summer: same day
    ("2024-03-12 03:00", "9700"),
]

PATHS = {
    "daily_tie": DAILY_TIE,
    "weekly_tie": WEEKLY_TIE,
    "drawdown_tie": DRAWDOWN_TIE,
    "dst": DST,
}


def moment(text: str) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=UTC)


def state(equity: str, at: datetime) -> AccountState:
    money = Money(amount=Decimal(equity), currency="USD")
    return AccountState(account_id=ACCOUNT_ID, balance=money, equity=money, time=at)


def backtest_side(path: EquityPath, risk: RiskPolicy) -> list[str | None]:
    guard = LossLimitGuard(risk, "USD", float(path[0][1]), moment(path[0][0]))
    out: list[str | None] = []
    for text, equity in path:
        guard.mark(float(equity), moment(text))
        out.append(guard.block_reason())
    return out


def live_side(path: EquityPath, risk: RiskPolicy) -> list[str | None]:
    """What the desk loop does at each bar close: roll the book, engage the kill switch if
    the drawdown limit is hit, then have the risk manager judge an entry."""
    first = moment(path[0][0])
    book = RiskBook.start(state(path[0][1], first), first)
    engaged = False
    out: list[str | None] = []
    for text, equity in path:
        now, account = moment(text), state(equity, moment(text))
        book = book.update(account, now)
        engaged = engaged or book.drawdown_hit(risk, account.equity)
        proposal = TradeProposal(
            symbol="EURUSD",
            side=Side.BUY,
            entry_price=Decimal("1.10010"),
            stop_price=Decimal("1.09810"),
            size_multiplier=Decimal(1),
            strategy="parity",
            signal_time=now,
        )
        quote = Quote(symbol="EURUSD", time=now, bid=Decimal("1.10000"), ask=Decimal("1.10010"))
        evaluation = evaluate(
            proposal,
            risk,
            book,
            account,
            (),
            {"EURUSD": quote},
            now,
            {"EUR": CurrencyEvents(), "USD": CurrencyEvents()},
            RiskSettings(),
            kill_switch_engaged=engaged,
        )
        out.append(reason_of(evaluation.verdict.approved, evaluation.verdict.reasons))
    return out


def reason_of(approved: bool, reasons: tuple[str, ...]) -> str | None:
    if approved:
        return None
    first = reasons[0]
    for prefix, name in (
        ("kill switch", "kill_switch"),
        ("daily loss limit", "daily_limit"),
        ("weekly loss limit", "weekly_limit"),
    ):
        if first.startswith(prefix):
            return name
    raise AssertionError(f"rejected for a reason outside the loss limits: {first}")


@pytest.mark.parametrize("name", PATHS)
def test_the_backtest_guard_and_the_live_risk_manager_block_the_same_marks(name: str) -> None:
    path = PATHS[name]
    backtest, live = backtest_side(path, LIMITS), live_side(path, LIMITS)
    assert backtest == live, [
        (t, e, b, v) for (t, e), b, v in zip(path, backtest, live, strict=True) if b != v
    ]
    # Not vacuous: each path has marks that are blocked and marks that are not.
    assert any(r is not None for r in live) and any(r is None for r in live)


def test_each_threshold_is_blocked_as_its_own_limit() -> None:
    assert backtest_side(DAILY_TIE, LIMITS)[2] == "daily_limit"
    assert backtest_side(WEEKLY_TIE, LIMITS)[8] == "weekly_limit"
    assert backtest_side(DRAWDOWN_TIE, LIMITS)[5:] == ["kill_switch"] * 4
    assert backtest_side(DST, LIMITS)[4] == "daily_limit"
