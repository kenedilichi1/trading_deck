"""The RiskBook: day and week boundaries on the 17:00 New York trade date, peak equity, and
the loss-limit queries. Test policy: daily 2%, weekly 5%, max drawdown 10%."""

from datetime import UTC, date, datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from desk.risk.domain.book import RiskBook, trade_date_of, week_start_of
from desk.shared.domain.money import CurrencyMismatch, Money
from tests.risk.risk_fixtures import account, policy, usd, utc

POLICY = policy()


def book_at(when: str, equity: int = 10_000) -> RiskBook:
    return RiskBook.start(account(equity), utc(when))


# --- the trade date and the week ------------------------------------------------------------


@pytest.mark.parametrize(
    ("when", "expected"),
    [
        ("2026-12-01 08:00", date(2026, 12, 1)),  # Tuesday morning
        ("2026-12-01 21:59", date(2026, 12, 1)),  # 16:59 New York (EST, UTC-5)
        ("2026-12-01 22:00", date(2026, 12, 2)),  # 17:00 New York starts Wednesday
        ("2026-07-01 20:59", date(2026, 7, 1)),  # 16:59 New York (EDT, UTC-4)
        ("2026-07-01 21:00", date(2026, 7, 2)),  # 17:00 EDT
    ],
)
def test_trade_date_rolls_at_17_new_york(when: str, expected: date) -> None:
    assert trade_date_of(utc(when)) == expected


@pytest.mark.parametrize(
    ("trade_date", "monday"),
    [
        (date(2026, 12, 7), date(2026, 12, 7)),  # Monday (opened Sunday 17:00 New York)
        (date(2026, 12, 11), date(2026, 12, 7)),  # Friday
        (date(2026, 12, 12), date(2026, 12, 7)),  # Saturday: Friday evening, market shut
        (date(2026, 12, 13), date(2026, 12, 7)),  # Sunday before 17:00 New York
    ],
)
def test_week_starts_on_the_monday_trade_date(trade_date: date, monday: date) -> None:
    assert week_start_of(trade_date) == monday


# --- start ----------------------------------------------------------------------------------


def test_start_takes_every_baseline_from_current_equity() -> None:
    book = book_at("2026-12-02 10:00", 10_000)  # Wednesday
    assert book.account_id == "paper-1"
    assert book.trade_date == date(2026, 12, 2)
    assert book.week_start == date(2026, 11, 30)
    assert book.day_start_equity == usd(10_000)
    assert book.week_start_equity == usd(10_000)
    assert book.peak_equity == usd(10_000)
    assert book.last_update == utc("2026-12-02 10:00")


def test_book_is_immutable() -> None:
    book = book_at("2026-12-02 10:00")
    with pytest.raises(ValidationError):
        book.peak_equity = usd(1)  # type: ignore[misc]


# --- update ---------------------------------------------------------------------------------


def test_same_trade_date_keeps_the_baselines_and_raises_the_peak() -> None:
    book = book_at("2026-12-02 10:00").update(account(10_300), utc("2026-12-02 15:00"))
    assert book.day_start_equity == usd(10_000)
    assert book.week_start_equity == usd(10_000)
    assert book.peak_equity == usd(10_300)
    assert book.last_update == utc("2026-12-02 15:00")


def test_peak_never_falls() -> None:
    book = book_at("2026-12-02 10:00").update(account(10_300), utc("2026-12-02 11:00"))
    book = book.update(account(9_000), utc("2026-12-02 12:00"))
    assert book.peak_equity == usd(10_300)


def test_the_17_new_york_roll_starts_a_new_day_but_not_a_new_week() -> None:
    book = book_at("2026-12-02 10:00").update(account(9_900), utc("2026-12-02 22:00"))
    assert book.trade_date == date(2026, 12, 3)
    assert book.day_start_equity == usd(9_900)
    assert book.week_start == date(2026, 11, 30)
    assert book.week_start_equity == usd(10_000)


def test_one_minute_before_the_roll_is_still_the_same_day() -> None:
    book = book_at("2026-12-02 10:00").update(account(9_900), utc("2026-12-02 21:59"))
    assert book.trade_date == date(2026, 12, 2)
    assert book.day_start_equity == usd(10_000)


def test_weekend_gap_rolls_day_and_week_at_the_sunday_open() -> None:
    friday = book_at("2026-12-04 20:00")  # Friday 15:00 New York
    saturday = friday.update(account(9_950), utc("2026-12-05 12:00"))
    assert saturday.week_start == date(2026, 11, 30)  # market shut, same week
    sunday_open = saturday.update(account(9_800), utc("2026-12-06 22:05"))  # Sun 17:05 EST
    assert sunday_open.trade_date == date(2026, 12, 7)
    assert sunday_open.week_start == date(2026, 12, 7)
    assert sunday_open.day_start_equity == usd(9_800)
    assert sunday_open.week_start_equity == usd(9_800)


def test_week_rolls_at_17_edt_on_the_sunday_dst_starts() -> None:
    # US DST starts Sunday 8 March 2026: 17:00 New York is 21:00 UTC that evening.
    friday = book_at("2026-03-06 15:00")
    before = friday.update(account(9_900), utc("2026-03-08 20:59"))
    assert before.week_start == date(2026, 3, 2)
    after = before.update(account(9_900), utc("2026-03-08 21:30"))
    assert after.week_start == date(2026, 3, 9)
    assert after.week_start_equity == usd(9_900)


def test_week_rolls_at_17_est_on_the_sunday_dst_ends() -> None:
    # US DST ends Sunday 1 November 2026: 17:00 New York is 22:00 UTC that evening.
    friday = book_at("2026-10-30 15:00")
    before = friday.update(account(9_900), utc("2026-11-01 21:30"))
    assert before.week_start == date(2026, 10, 26)
    after = before.update(account(9_900), utc("2026-11-01 22:00"))
    assert after.week_start == date(2026, 11, 2)


def test_a_book_older_than_a_week_rolls_both_on_restart() -> None:
    old = book_at("2026-12-01 10:00", 10_000).update(account(12_000), utc("2026-12-01 11:00"))
    restarted = old.update(account(11_000), utc("2026-12-10 09:00"))
    assert restarted.trade_date == date(2026, 12, 10)
    assert restarted.week_start == date(2026, 12, 7)
    assert restarted.day_start_equity == usd(11_000)
    assert restarted.week_start_equity == usd(11_000)
    assert restarted.peak_equity == usd(12_000)  # the peak survives restarts


def test_update_at_the_same_time_is_idempotent() -> None:
    book = book_at("2026-12-02 10:00").update(account(9_950), utc("2026-12-02 11:00"))
    assert book.update(account(9_950), utc("2026-12-02 11:00")) == book


def test_update_refuses_time_going_backwards() -> None:
    book = book_at("2026-12-02 10:00")
    with pytest.raises(ValueError, match="earlier"):
        book.update(account(10_000), utc("2026-12-02 09:59"))


def test_update_refuses_another_account() -> None:
    book = book_at("2026-12-02 10:00")
    with pytest.raises(ValueError, match="paper-2"):
        book.update(account(10_000, account_id="paper-2"), utc("2026-12-02 11:00"))


def test_update_refuses_another_currency() -> None:
    book = book_at("2026-12-02 10:00")
    eur = Money(amount=book.peak_equity.amount, currency="EUR")
    state = account().model_copy(update={"balance": eur, "equity": eur})
    with pytest.raises(CurrencyMismatch):
        book.update(state, utc("2026-12-02 11:00"))


# --- loss limits ----------------------------------------------------------------------------


def test_daily_limit_counts_equity_exactly_at_the_limit_as_hit() -> None:
    book = book_at("2026-12-02 10:00", 10_000)  # 2% of 10,000: limit at 9,800
    assert not book.daily_limit_hit(POLICY, usd("9800.01"))
    assert book.daily_limit_hit(POLICY, usd(9_800))
    assert book.daily_limit_hit(POLICY, usd(9_000))


def test_weekly_limit_uses_the_week_start_equity() -> None:
    book = book_at("2026-11-30 10:00", 10_000).update(account(9_900), utc("2026-12-02 10:00"))
    assert book.day_start_equity == usd(9_900)
    # 5% of the week's 10,000: limit at 9,500 (not 5% of today's 9,900).
    assert not book.weekly_limit_hit(POLICY, usd("9500.01"))
    assert book.weekly_limit_hit(POLICY, usd(9_500))


def test_drawdown_is_measured_from_the_peak() -> None:
    book = book_at("2026-12-02 10:00", 10_000).update(account(12_000), utc("2026-12-02 11:00"))
    # 10% below the 12,000 peak: 10,800.
    assert not book.drawdown_hit(POLICY, usd("10800.01"))
    assert book.drawdown_hit(POLICY, usd(10_800))


def test_limits_refuse_equity_in_another_currency() -> None:
    book = book_at("2026-12-02 10:00")
    with pytest.raises(CurrencyMismatch):
        book.daily_limit_hit(POLICY, Money(amount=book.peak_equity.amount, currency="EUR"))


def test_update_stores_last_update_in_utc() -> None:
    lagos = timezone(timedelta(hours=1))
    book = book_at("2026-12-02 10:00").update(
        account(10_000), datetime(2026, 12, 2, 12, 0, tzinfo=lagos)
    )
    assert book.last_update == utc("2026-12-02 11:00")
    assert book.last_update.utcoffset() == timedelta(0)
    assert book.last_update.tzinfo is UTC


# --- M5a: missed-roll equity recovery ----------------------------------------


def test_reconstruct_roll_equity_subtracts_post_roll_pnl() -> None:
    from desk.risk.domain.book import reconstruct_roll_equity

    # Current equity is 9,800 after a -150 loss and a -50 loss since the roll.
    # Equity at the roll boundary was 10,000.
    recovered = reconstruct_roll_equity(usd(9_800), [usd(-150), usd(-50)])
    assert recovered == usd(10_000)


def test_recover_from_fills_reconstructs_day_and_week_after_missed_roll() -> None:
    # Friday 15:00 NY (20:00 UTC), equity 10,000.
    friday = book_at("2026-12-04 20:00", 10_000)
    # Restart Monday 10:00 UTC after a -250 loss taken since Sunday 17:00 NY open.
    recovered = friday.recover_from_fills(
        account(9_750),
        utc("2026-12-07 10:00"),
        day_realised_pnls=[usd(-250)],
        week_realised_pnls=[usd(-250)],
    )
    assert recovered.trade_date == date(2026, 12, 7)
    assert recovered.week_start == date(2026, 12, 7)
    assert recovered.day_start_equity == usd(10_000)
    assert recovered.week_start_equity == usd(10_000)
    # A further loss of 0 still sees the real -250 (2.5%) daily breach!
    assert recovered.daily_limit_hit(POLICY, usd(9_750))


def test_recover_from_fills_keeps_same_day_baselines_when_no_roll_missed() -> None:
    book = book_at("2026-12-02 10:00", 10_000)
    same_day = book.recover_from_fills(
        account(9_900),
        utc("2026-12-02 14:00"),
        day_realised_pnls=[usd(-100)],
        week_realised_pnls=[usd(-100)],
    )
    assert same_day.day_start_equity == usd(10_000)
    assert same_day.week_start_equity == usd(10_000)
    assert same_day.peak_equity == usd(10_000)


def test_recover_from_fills_handles_distinct_day_and_week_pnl() -> None:
    # Monday 10:00 UTC -> Tuesday 10:00 UTC: day rolled, week did NOT roll.
    monday = book_at("2026-12-07 10:00", 10_000)
    tuesday = monday.recover_from_fills(
        account(9_800),
        utc("2026-12-08 10:00"),
        day_realised_pnls=[usd(-150)],
        week_realised_pnls=[usd(-200)],
    )
    assert tuesday.trade_date == date(2026, 12, 8)
    assert tuesday.day_start_equity == usd(9_950)
    assert tuesday.week_start_equity == usd(10_000)  # week did not roll, kept Monday baseline


def test_recover_from_fills_rejects_wrong_account_and_backwards_time() -> None:
    book = book_at("2026-12-02 10:00", 10_000)
    other = account(10_000).model_copy(update={"account_id": "other-acct"})
    with pytest.raises(ValueError, match="can't take the account state"):
        book.recover_from_fills(
            other,
            utc("2026-12-02 11:00"),
            day_realised_pnls=[],
            week_realised_pnls=[],
        )
    with pytest.raises(ValueError, match="earlier than the last update"):
        book.recover_from_fills(
            account(10_000),
            utc("2026-12-02 09:00"),
            day_realised_pnls=[],
            week_realised_pnls=[],
        )
