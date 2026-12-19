"""The risk manager's checks, one by one and in order.

Unless a test says otherwise: a USD account with 10,000 equity, the test policy (0.5% per
trade, daily 2% / weekly 5% / drawdown 10%, 1.5% per currency, 3 open trades, 30:1), and an
EURUSD buy at 1.10012 with a 20-pip stop. With 0.2 pip slippage and 3.5 USD commission per
side per lot a stop-out costs 0.00209 USD per unit, so the trade sizes 23,000 units.
"""

import random
from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from pydantic import ValidationError

from desk.market_data.domain.instrument import INSTRUMENTS
from desk.market_data.domain.quote import Quote
from desk.risk.domain.book import RiskBook, trade_date_of, week_start_of
from desk.risk.domain.manager import (
    CurrencyEvents,
    Evaluation,
    RiskSettings,
    ShockLevel,
    TradeProposal,
    evaluate,
)
from desk.risk.domain.policy import RiskPolicy
from desk.risk.domain.sizing import notional_per_unit, risk_at_stop, stop_out_loss_per_unit
from desk.shared.domain.money import Money
from desk.shared.domain.primitives import Side
from desk.trading.domain.account import AccountState
from desk.trading.domain.position import Position
from tests.risk.risk_fixtures import account, policy, utc

NOW = utc("2026-12-02 10:00")  # a Wednesday
D = Decimal
CURRENCIES = ("EUR", "USD", "GBP", "AUD", "JPY")
QUIET = {c: CurrencyEvents() for c in CURRENCIES}


def proposal(**overrides: Any) -> TradeProposal:
    fields: dict[str, Any] = {
        "symbol": "EURUSD",
        "side": Side.BUY,
        "entry_price": D("1.10012"),
        "stop_price": D("1.09812"),
        "take_profit_price": None,
        "size_multiplier": D(1),
        "strategy": "ema_crossover",
        "signal_time": NOW,
    }
    return TradeProposal(**(fields | overrides))


def quote(symbol: str = "EURUSD", *, age: float = 0, bid: str = "", ask: str = "") -> Quote:
    defaults = {"EURUSD": ("1.10000", "1.10012"), "GBPUSD": ("1.30000", "1.30012")}
    defaults |= {"USDJPY": ("150.000", "150.012"), "AUDUSD": ("0.65000", "0.65012")}
    b, a = defaults[symbol]
    return Quote(
        symbol=symbol,
        time=NOW - timedelta(seconds=age),
        bid=D(bid or b),
        ask=D(ask or a),
    )


def position(
    symbol: str = "GBPUSD",
    *,
    units: int = 10_000,
    entry: str = "1.30000",
    stop: str = "1.29800",
    side: Side = Side.BUY,
    pid: str = "p1",
) -> Position:
    return Position(
        id=pid,
        client_id=f"c-{pid}",
        symbol=symbol,
        side=side,
        units=units,
        entry_price=D(entry),
        stop_price=D(stop),
        take_profit_price=None,
        opened_at=NOW - timedelta(hours=5),
    )


def book(
    *,
    day: int | str = 10_000,
    week: int | str = 10_000,
    peak: int | str = 10_000,
    currency: str = "USD",
    account_id: str = "paper-1",
) -> RiskBook:
    def money(amount: int | str) -> Money:
        return Money(amount=D(amount), currency=currency)

    today = trade_date_of(NOW)
    return RiskBook(
        account_id=account_id,
        trade_date=today,
        day_start_equity=money(day),
        week_start=week_start_of(today),
        week_start_equity=money(week),
        peak_equity=money(peak),
        last_update=NOW - timedelta(hours=1),
    )


def run(
    trade: TradeProposal | None = None,
    *,
    risk_policy: RiskPolicy | None = None,
    risk_book: RiskBook | None = None,
    state: AccountState | None = None,
    positions: Sequence[Position] = (),
    quotes: Mapping[str, Quote] | None = None,
    events: Mapping[str, CurrencyEvents] = QUIET,
    settings: RiskSettings | None = None,
    killed: bool = False,
    now: datetime = NOW,
) -> Evaluation:
    trade = trade or proposal()
    return evaluate(
        trade,
        risk_policy or policy(),
        risk_book or book(),
        state or account(10_000),
        positions,
        {trade.symbol: quote(trade.symbol)} if quotes is None else quotes,
        now,
        events,
        settings or RiskSettings(),
        kill_switch_engaged=killed,
    )


def rejected_for(result: Evaluation, text: str) -> bool:
    return (
        not result.verdict.approved
        and result.verdict.units == 0
        and bool(result.verdict.reasons)
        and text in result.verdict.reasons[0]
    )


# --- the records ----------------------------------------------------------------------------


def test_settings_defaults_match_research() -> None:
    settings = RiskSettings()
    assert settings.max_quote_age == 30
    assert settings.min_stop_pips == D("1.0")
    assert settings.slippage_pips == D("0.2")
    assert settings.commission_per_lot == D("3.5")


@pytest.mark.parametrize("multiplier", [D("1.01"), D("-0.1"), D("NaN")])
def test_proposal_multiplier_stays_in_zero_to_one(multiplier: Decimal) -> None:
    with pytest.raises(ValidationError):
        proposal(size_multiplier=multiplier)


def test_proposal_stop_must_be_on_the_losing_side() -> None:
    with pytest.raises(ValidationError, match="stop"):
        proposal(side=Side.SELL)


def test_proposal_take_profit_must_be_on_the_winning_side() -> None:
    with pytest.raises(ValidationError, match="take profit"):
        proposal(take_profit_price=D("1.09000"))


# --- a clean trade --------------------------------------------------------------------------


def test_a_clean_trade_is_approved_and_sized() -> None:
    result = run()
    assert result.verdict.approved
    assert result.verdict.units == 23_000
    assert not result.engage_kill_switch
    assert result.loss_limit is None
    assert result.verdict.reasons  # the approval explains its size


def test_a_book_of_another_account_is_a_programming_error() -> None:
    with pytest.raises(ValueError, match="paper-2"):
        run(risk_book=book(account_id="paper-2"))


# --- 1. kill switch -------------------------------------------------------------------------


def test_1_kill_switch_engaged_rejects() -> None:
    assert rejected_for(run(killed=True), "kill switch")


# --- 2. leverage cap ------------------------------------------------------------------------


def test_2_no_leverage_cap_rejects() -> None:
    result = run(risk_policy=policy(leverage=None))
    assert rejected_for(result, "owner has not set a leverage cap")


# --- 3. pair --------------------------------------------------------------------------------


def test_3_pair_not_allowed_rejects() -> None:
    result = run(
        proposal(symbol="GBPUSD", entry_price=D("1.30012"), stop_price=D("1.29812")),
        risk_policy=policy(allowed_pairs=["EURUSD"]),
    )
    assert rejected_for(result, "GBPUSD is not in allowed_pairs")


# --- 4. stale quote -------------------------------------------------------------------------


def test_4_missing_quote_rejects() -> None:
    assert rejected_for(run(quotes={}), "no quote for EURUSD")


def test_4_quote_older_than_the_maximum_rejects() -> None:
    assert rejected_for(run(quotes={"EURUSD": quote(age=30.001)}), "stale")


def test_4_quote_exactly_at_the_maximum_age_is_fresh() -> None:
    assert run(quotes={"EURUSD": quote(age=30)}).verdict.approved


def test_4_max_quote_age_comes_from_the_settings() -> None:
    result = run(quotes={"EURUSD": quote(age=10)}, settings=RiskSettings(max_quote_age=5))
    assert rejected_for(result, "stale")


def test_4_quote_far_in_the_future_rejects() -> None:
    assert rejected_for(run(quotes={"EURUSD": quote(age=-31)}), "ahead")


# --- 5. loss limits -------------------------------------------------------------------------


def test_5_daily_limit_rejects_until_the_next_trade_date() -> None:
    result = run(state=account(9_800))  # 2% below the 10,000 day start
    assert rejected_for(result, "daily loss limit")
    assert result.loss_limit == "daily"
    assert not result.engage_kill_switch


def test_5_next_trade_date_resets_the_daily_limit() -> None:
    # The same equity after the 17:00 New York roll is the new day's baseline.
    later = NOW.replace(hour=22, minute=30)
    result = run(
        state=account(9_800),
        quotes={"EURUSD": quote().model_copy(update={"time": later})},
        now=later,
    )
    assert result.verdict.approved


def test_5_weekly_limit_rejects() -> None:
    # Day start 9,600 (floor 9,408); week start 10,000 (floor 9,500).
    result = run(risk_book=book(day=9_600), state=account(9_500))
    assert rejected_for(result, "weekly loss limit")
    assert result.loss_limit == "weekly"
    assert not result.engage_kill_switch


def test_5_drawdown_engages_the_kill_switch_and_rejects() -> None:
    # Peak 11,000 (floor 9,900); day and week start 9,950 (floors 9,751 and 9,452.5).
    result = run(risk_book=book(day=9_950, week=9_950, peak=11_000), state=account(9_900))
    assert rejected_for(result, "drawdown")
    assert result.loss_limit == "drawdown"
    assert result.engage_kill_switch


def test_5_drawdown_still_engages_when_the_daily_limit_rejects_first() -> None:
    result = run(state=account(9_000))  # daily, weekly and drawdown all hit
    assert rejected_for(result, "daily loss limit")
    assert result.engage_kill_switch
    assert any("drawdown" in r for r in result.verdict.reasons)


def test_5_drawdown_engages_even_when_an_earlier_check_rejects() -> None:
    result = run(state=account(9_000), quotes={})
    assert rejected_for(result, "no quote")
    assert result.engage_kill_switch


def test_5_the_peak_is_raised_from_the_account_before_the_limits_are_checked() -> None:
    # A stored book with an old peak of 10,000 and equity now at 12,000: the drawdown floor
    # is 10,800 of the new peak, so 12,000 is fine but the book must not lag behind.
    assert run(state=account(12_000)).verdict.approved


# --- 6. open trades -------------------------------------------------------------------------


def test_6_max_open_trades_reached_rejects() -> None:
    open_trades = [position(pid=f"p{i}", stop="1.30100") for i in range(3)]  # stops in profit
    assert rejected_for(run(positions=open_trades), "max_open_trades")


def test_6_one_below_max_open_trades_is_allowed() -> None:
    open_trades = [position(pid=f"p{i}", stop="1.30100") for i in range(2)]
    assert run(positions=open_trades).verdict.approved


# --- 7. news --------------------------------------------------------------------------------


def test_7_blackout_on_either_currency_rejects() -> None:
    events = QUIET | {"USD": CurrencyEvents(blackout=True)}
    assert rejected_for(run(events=events), "blackout on USD")


def test_7_severe_shock_on_either_currency_rejects() -> None:
    events = QUIET | {"EUR": CurrencyEvents(shock="severe")}
    assert rejected_for(run(events=events), "severe shock on EUR")


def test_7_elevated_shock_shrinks_the_size() -> None:
    result = run(events=QUIET | {"EUR": CurrencyEvents(shock="elevated")})
    assert result.verdict.approved
    assert result.verdict.units == 11_000  # 25 / 0.00209 = 11,961
    assert any("elevated shock on EUR" in r for r in result.verdict.reasons)


def test_7_elevated_shock_on_both_currencies_applies_the_multiplier_once() -> None:
    events = QUIET | {
        "EUR": CurrencyEvents(shock="elevated"),
        "USD": CurrencyEvents(shock="elevated"),
    }
    assert run(events=events).verdict.units == 11_000


def test_7_missing_event_data_fails_closed() -> None:
    events = {c: e for c, e in QUIET.items() if c != "EUR"}
    assert rejected_for(run(events=events), "no market-event data for EUR")


# --- 8. size --------------------------------------------------------------------------------


def test_8_size_multiplier_shrinks_the_size() -> None:
    assert run(proposal(size_multiplier=D("0.5"))).verdict.units == 11_000


def test_8_stop_closer_than_the_minimum_rejects() -> None:
    result = run(proposal(entry_price=D("1.10012"), stop_price=D("1.10003")))  # 0.9 pip
    assert rejected_for(result, "min_stop_pips")


def test_8_min_stop_comes_from_the_settings() -> None:
    result = run(settings=RiskSettings(min_stop_pips=D(25)))
    assert rejected_for(result, "min_stop_pips")


def test_8_size_below_min_units_rejects() -> None:
    small = account(100)
    result = run(state=small, risk_book=book(day=100, week=100, peak=100))
    assert rejected_for(result, "min_units")


def test_8_zero_size_multiplier_rejects() -> None:
    assert rejected_for(run(proposal(size_multiplier=D(0))), "min_units")


def test_8_leverage_caps_the_size() -> None:
    # 1% risk and a 1-pip stop (0.00019 USD per unit with costs): 100 / 0.00019 = 526,315
    # units by risk, but 30:1 on 10,000 USD is 300,000 / 1.10012 = 272,697 EUR.
    risk_policy = policy(
        per_trade={"risk_pct": "1.0", "max_risk_pct": "1.0", "require_stop_loss": True},
        exposure={"max_risk_per_currency_pct": "5", "max_open_trades": 3},
    )
    result = run(proposal(stop_price=D("1.10002")), risk_policy=risk_policy)
    assert result.verdict.approved
    assert result.verdict.units == 272_000
    assert any("leverage" in r for r in result.verdict.reasons)


def test_8_a_pair_that_cannot_be_converted_rejects() -> None:
    eur = Money(amount=D(10_000), currency="EUR")
    state = AccountState(account_id="paper-1", balance=eur, equity=eur, time=None)
    trade = proposal(symbol="GBPUSD", entry_price=D("1.30012"), stop_price=D("1.29812"))
    result = run(trade, state=state, risk_book=book(currency="EUR"))
    assert rejected_for(result, "converted")


# --- 9. per-currency exposure ---------------------------------------------------------------


def test_9_units_are_reduced_to_fit_the_currency_cap() -> None:
    # Cap 150 USD. A GBPUSD long of 50,000 with a 20-pip stop risks 104.5 USD, so this
    # trade may risk 45.5 USD: 45.5 / 0.00209 = 21,770 -> 21,000 (not 23,000).
    result = run(positions=[position(units=50_000)])
    assert result.verdict.approved
    assert result.verdict.units == 21_000
    assert any("USD exposure" in r for r in result.verdict.reasons)


def test_9_rejects_when_the_cap_leaves_less_than_min_units() -> None:
    # 71,000 units risk 148.39 USD; 1.61 USD of room buys 770 units.
    result = run(positions=[position(units=71_000)])
    assert rejected_for(result, "USD exposure")


def test_9_base_currency_counts_too() -> None:
    # An open EURUSD long counts against EUR as well as USD.
    result = run(positions=[position("EURUSD", units=50_000, entry="1.10000", stop="1.09800")])
    assert result.verdict.units == 21_000
    assert any("EUR exposure" in r or "USD exposure" in r for r in result.verdict.reasons)


def test_9_a_stop_in_profit_carries_no_open_risk() -> None:
    result = run(positions=[position(units=1_000_000, stop="1.30100")])
    assert result.verdict.units == 23_000


def test_9_an_unmeasurable_position_fails_closed() -> None:
    result = run(positions=[position("XAUUSD", entry="2000.00", stop="1990.00")])
    assert rejected_for(result, "XAUUSD")


# --- order: the first failing check gives the reason ----------------------------------------


def test_order_kill_switch_before_leverage() -> None:
    assert rejected_for(run(killed=True, risk_policy=policy(leverage=None)), "kill switch")


def test_order_leverage_before_pair() -> None:
    trade = proposal(symbol="GBPUSD", entry_price=D("1.30012"), stop_price=D("1.29812"))
    risk_policy = policy(leverage=None, allowed_pairs=["EURUSD"])
    assert rejected_for(run(trade, risk_policy=risk_policy), "leverage cap")


def test_order_pair_before_stale_quote() -> None:
    trade = proposal(symbol="GBPUSD", entry_price=D("1.30012"), stop_price=D("1.29812"))
    result = run(trade, risk_policy=policy(allowed_pairs=["EURUSD"]), quotes={})
    assert rejected_for(result, "allowed_pairs")


def test_order_stale_quote_before_loss_limits() -> None:
    assert rejected_for(run(quotes={}, state=account(9_800)), "no quote")


def test_order_loss_limits_before_open_trades() -> None:
    open_trades = [position(pid=f"p{i}", stop="1.30100") for i in range(3)]
    assert rejected_for(run(positions=open_trades, state=account(9_800)), "daily loss limit")


def test_order_open_trades_before_news() -> None:
    open_trades = [position(pid=f"p{i}", stop="1.30100") for i in range(3)]
    events = QUIET | {"USD": CurrencyEvents(blackout=True)}
    assert rejected_for(run(positions=open_trades, events=events), "max_open_trades")


def test_order_news_before_size() -> None:
    events = QUIET | {"USD": CurrencyEvents(blackout=True)}
    assert rejected_for(run(proposal(size_multiplier=D(0)), events=events), "blackout")


def test_order_size_before_exposure() -> None:
    trade = proposal(stop_price=D("1.10003"))  # too close
    assert rejected_for(run(trade, positions=[position(units=71_000)]), "min_stop_pips")


# --- property -------------------------------------------------------------------------------


@pytest.mark.parametrize("seed", range(20))
def test_approved_trades_stay_within_every_budget(seed: int) -> None:
    rng = random.Random(seed)
    settings = RiskSettings()
    levels: tuple[ShockLevel, ...] = ("none", "elevated")
    approvals = 0
    for _ in range(100):
        symbol = rng.choice(["EURUSD", "GBPUSD", "AUDUSD", "USDJPY"])
        instrument = INSTRUMENTS[symbol]
        tick = instrument.tick
        side = rng.choice([Side.BUY, Side.SELL])
        q = quote(symbol)
        entry = q.ask if side is Side.BUY else q.bid
        stop = entry - side.sign * tick * rng.randint(5, 3000)
        risk_pct = D(rng.randint(1, 100)) / 100
        cap_pct = max(risk_pct, D(rng.randint(1, 300)) / 100)
        leverage = D(rng.choice([1, 5, 30, 100, 500]))
        risk_policy = policy(
            per_trade={"risk_pct": str(risk_pct), "max_risk_pct": "1", "require_stop_loss": True},
            exposure={"max_risk_per_currency_pct": str(cap_pct), "max_open_trades": 3},
            leverage={"max_leverage": str(leverage)},
        )
        equity = D(rng.randint(10_000, 50_000_000)) / 100
        mult = D(rng.randint(0, 100)) / 100
        shock = rng.choice(levels)
        events = QUIET | {instrument.base: CurrencyEvents(shock=shock)}
        open_positions = [
            position(
                units=rng.randint(1, 100) * 1000, stop=f"1.29{rng.randint(10, 99)}", pid=f"p{i}"
            )
            for i in range(rng.randint(0, 2))
        ]
        result = run(
            proposal(
                symbol=symbol, side=side, entry_price=entry, stop_price=stop, size_multiplier=mult
            ),
            risk_policy=risk_policy,
            risk_book=book(day=str(equity), week=str(equity), peak=str(equity)),
            state=account(str(equity)),
            positions=open_positions,
            quotes={symbol: q},
            events=events,
        )
        if not result.verdict.approved:
            continue
        approvals += 1
        units = result.verdict.units
        per_unit = stop_out_loss_per_unit(
            instrument,
            "USD",
            side=side,
            entry=entry,
            stop=stop,
            slippage_pips=settings.slippage_pips,
            commission_per_lot=settings.commission_per_lot,
        )
        shock_mult = D("0.5") if shock == "elevated" else D(1)
        assert units * per_unit <= equity * risk_pct / 100 * mult * shock_mult
        assert units * notional_per_unit(instrument, "USD", entry) <= leverage * equity
        assert units >= instrument.min_units and units % instrument.unit_step == 0
        for currency in (instrument.base, instrument.quote):
            open_risk = sum(
                (
                    risk_at_stop(
                        INSTRUMENTS[p.symbol],
                        "USD",
                        side=p.side,
                        units=p.units,
                        entry=p.entry_price,
                        stop=p.stop_price,
                        slippage_pips=settings.slippage_pips,
                        commission_per_lot=settings.commission_per_lot,
                    )
                    for p in open_positions
                    if currency in (INSTRUMENTS[p.symbol].base, INSTRUMENTS[p.symbol].quote)
                ),
                D(0),
            )
            assert open_risk + units * per_unit <= equity * cap_pct / 100
    assert approvals > 10  # the property is not vacuous
