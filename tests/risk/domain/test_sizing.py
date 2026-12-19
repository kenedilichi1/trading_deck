"""Decimal sizing. Unless a test says otherwise: EURUSD in a USD account, 10,000 USD equity
risking 0.5% (50 USD), slippage 0.2 pip and commission 3.5 USD per side per lot. A 20-pip
stop then loses 0.0020 + 0.00002 + 2 x 0.000035 = 0.00209 USD per unit."""

import random
from decimal import Decimal, localcontext

import pytest

from desk.market_data.domain.instrument import INSTRUMENTS, Instrument
from desk.research.domain import sizing as research
from desk.risk.domain.sizing import (
    Sizing,
    UnsupportedConversion,
    notional_per_unit,
    quote_to_account_rate,
    risk_at_stop,
    size_position,
    stop_out_loss_per_unit,
    units_for_leverage,
    units_for_risk,
)
from desk.shared.domain.money import Money
from desk.shared.domain.primitives import Side

EURUSD = INSTRUMENTS["EURUSD"]
USDJPY = INSTRUMENTS["USDJPY"]
EURGBP = Instrument(
    symbol="EURGBP",
    base="EUR",
    quote="GBP",
    digits=5,
    pip_size=Decimal("0.0001"),
    min_units=1000,
    unit_step=1000,
)
D = Decimal


def usd(amount: str | int) -> Money:
    return Money(amount=D(amount), currency="USD")


def loss(
    instrument: Instrument = EURUSD,
    side: Side = Side.BUY,
    entry: str = "1.10012",
    stop: str = "1.09812",
    slippage_pips: str = "0.2",
    commission_per_lot: str = "3.5",
) -> Decimal:
    return stop_out_loss_per_unit(
        instrument,
        "USD",
        side=side,
        entry=D(entry),
        stop=D(stop),
        slippage_pips=D(slippage_pips),
        commission_per_lot=D(commission_per_lot),
    )


def size(
    *,
    instrument: Instrument = EURUSD,
    side: Side = Side.BUY,
    entry: str = "1.10012",
    stop: str = "1.09812",
    equity: str = "10000",
    risk_pct: str = "0.5",
    multiplier: str = "1",
    max_leverage: str = "30",
    min_stop_pips: str = "1.0",
) -> Sizing:
    return size_position(
        instrument,
        side=side,
        entry=D(entry),
        stop=D(stop),
        equity=usd(equity),
        risk_pct=D(risk_pct),
        multiplier=D(multiplier),
        max_leverage=D(max_leverage),
        slippage_pips=D("0.2"),
        commission_per_lot=D("3.5"),
        min_stop_pips=D(min_stop_pips),
    )


# --- conversion -----------------------------------------------------------------------------


def test_quote_currency_is_the_account_currency() -> None:
    assert quote_to_account_rate(EURUSD, "USD", D("1.1")) == 1


def test_base_currency_is_the_account_currency_divides_by_price() -> None:
    assert quote_to_account_rate(USDJPY, "USD", D("150")) == D(1) / D(150)


def test_cross_pairs_are_refused_with_a_clear_error() -> None:
    with pytest.raises(UnsupportedConversion, match=r"EURGBP.*GBP.*USD"):
        quote_to_account_rate(EURGBP, "USD", D("0.85"))


def test_notional_per_unit_is_one_base_unit_in_the_account_currency() -> None:
    assert notional_per_unit(EURUSD, "USD", D("1.10000")) == D("1.10000")
    assert notional_per_unit(USDJPY, "USD", D("150.000")) == 1


# --- the loss of a full stop-out ------------------------------------------------------------


def test_stop_out_loss_covers_the_distance_slippage_and_both_commissions() -> None:
    assert loss() == D("0.00209")


def test_stop_out_loss_of_a_short() -> None:
    assert loss(side=Side.SELL, entry="1.09998", stop="1.10198", commission_per_lot="0") == D(
        "0.00202"
    )


def test_stop_out_loss_converts_at_the_exit_price_and_rounds_up() -> None:
    # USDJPY long: exits at 149.70 - 0.002, so 0.302 JPY per unit at that price.
    got = loss(USDJPY, entry="150.000", stop="149.700", commission_per_lot="0")
    with localcontext() as ctx:
        ctx.prec = 60
        exact = D("0.302") / D("149.698")
    assert got >= exact
    assert got - exact < D("1e-25")


def test_cross_pair_loss_is_refused() -> None:
    with pytest.raises(UnsupportedConversion):
        loss(EURGBP, entry="0.85000", stop="0.84800")


# --- units ----------------------------------------------------------------------------------


def test_units_for_risk_are_exact_with_decimals() -> None:
    # 50 / 0.0020 = 25,000 exactly; floats need a tolerance for this.
    assert units_for_risk(D(50), D("0.0020"), unit_step=1000) == 25_000


def test_units_for_risk_round_down_to_the_unit_step() -> None:
    assert units_for_risk(D(50), D("0.0030"), unit_step=1000) == 16_000


@pytest.mark.parametrize(("budget", "per_unit"), [(D(-1), D("0.002")), (D(50), D(0)), (D(0), D(1))])
def test_units_for_risk_are_never_negative(budget: Decimal, per_unit: Decimal) -> None:
    assert units_for_risk(budget, per_unit, unit_step=1000) == 0


def test_units_for_leverage() -> None:
    # 30:1 on 10,000 USD = 300,000 USD notional = 272,727 EUR at 1.1000.
    assert units_for_leverage(D(10_000), D(30), D("1.1"), unit_step=1000) == 272_000
    assert units_for_leverage(D(-5), D(30), D("1.1"), unit_step=1000) == 0


def test_size_spends_the_budget_net_of_costs() -> None:
    sizing = size()
    assert sizing.rejection is None
    assert sizing.units == 23_000  # 50 / 0.00209 = 23,923
    assert sizing.loss_per_unit == D("0.00209")
    assert sizing.budget == D(50)
    assert not sizing.capped_by_leverage


def test_size_multiplier_shrinks_the_budget() -> None:
    sizing = size(multiplier="0.5")
    assert sizing.budget == D(25)
    assert sizing.units == 11_000  # 25 / 0.00209 = 11,961


def test_size_is_capped_by_leverage() -> None:
    sizing = size(entry="1.10000", stop="1.09980", risk_pct="5")
    assert sizing.units == 272_000
    assert sizing.capped_by_leverage


def test_leverage_cap_for_a_usd_base_pair_counts_units_as_usd() -> None:
    sizing = size(instrument=USDJPY, entry="150.000", stop="149.980", risk_pct="5")
    assert sizing.units == 300_000
    assert sizing.capped_by_leverage


def test_stop_closer_than_the_minimum_is_rejected() -> None:
    sizing = size(entry="1.10000", stop="1.09991")  # 0.9 pip
    assert sizing.units == 0
    assert sizing.rejection is not None
    assert "min_stop_pips" in sizing.rejection


def test_stop_exactly_at_the_minimum_is_allowed() -> None:
    sizing = size(entry="1.10000", stop="1.09990", risk_pct="0.5", max_leverage="500")
    assert sizing.rejection is None


def test_stop_on_the_wrong_side_is_rejected() -> None:
    sizing = size(side=Side.SELL)  # a sell with its stop below the entry
    assert sizing.units == 0
    assert sizing.rejection is not None
    assert "wrong side" in sizing.rejection


def test_size_below_the_minimum_units_is_rejected() -> None:
    sizing = size(equity="100")  # 0.5 / 0.00209 = 239 units
    assert sizing.units == 0
    assert sizing.rejection is not None
    assert "min_units" in sizing.rejection


def test_zero_multiplier_is_rejected_as_below_minimum() -> None:
    sizing = size(multiplier="0")
    assert sizing.units == 0
    assert sizing.rejection is not None


def test_size_needs_equity_in_a_supported_account_currency() -> None:
    with pytest.raises(UnsupportedConversion):
        size(instrument=EURGBP, entry="0.85000", stop="0.84800")


# --- open risk of a position ----------------------------------------------------------------


def test_risk_at_stop_is_units_times_the_stop_out_loss() -> None:
    risk = risk_at_stop(
        EURUSD,
        "USD",
        side=Side.BUY,
        units=10_000,
        entry=D("1.10012"),
        stop=D("1.09812"),
        slippage_pips=D("0.2"),
        commission_per_lot=D("3.5"),
    )
    assert risk == D("20.9")


def test_risk_at_stop_is_zero_once_the_stop_locks_in_a_profit() -> None:
    risk = risk_at_stop(
        EURUSD,
        "USD",
        side=Side.BUY,
        units=10_000,
        entry=D("1.10000"),
        stop=D("1.10500"),
        slippage_pips=D("0.2"),
        commission_per_lot=D("3.5"),
    )
    assert risk == 0


# --- properties -----------------------------------------------------------------------------


def _random_case(rng: random.Random) -> dict[str, object]:
    instrument = rng.choice([EURUSD, USDJPY])
    pip = instrument.pip_size
    mid = D("1.10000") if instrument is EURUSD else D("150.000")
    entry = (mid + pip * D(rng.randint(-500, 500))).quantize(instrument.tick)
    side = rng.choice([Side.BUY, Side.SELL])
    distance_ticks = rng.randint(10, 3000)  # 1 to 300 pips
    stop = entry - side.sign * instrument.tick * distance_ticks
    return {
        "instrument": instrument,
        "side": side,
        "entry": entry,
        "stop": stop,
        "equity": D(rng.randint(10_000, 100_000_000)) / 100,
        "risk_pct": D(rng.randint(1, 200)) / 100,
        "multiplier": D(rng.randint(0, 100)) / 100,
        "max_leverage": D(rng.choice([1, 2, 10, 30, 50, 100, 500])),
        "slippage_pips": D(rng.randint(0, 20)) / 10,
        "commission_per_lot": D(rng.randint(0, 100)) / 10,
    }


@pytest.mark.parametrize("seed", range(20))
def test_a_stop_out_without_a_gap_never_loses_more_than_the_budget(seed: int) -> None:
    rng = random.Random(seed)
    for _ in range(200):
        case = _random_case(rng)
        instrument = case["instrument"]
        assert isinstance(instrument, Instrument)
        side, entry, stop = case["side"], case["entry"], case["stop"]
        assert isinstance(side, Side)
        assert isinstance(entry, Decimal) and isinstance(stop, Decimal)
        equity, risk_pct, mult = case["equity"], case["risk_pct"], case["multiplier"]
        lev, slip, comm = case["max_leverage"], case["slippage_pips"], case["commission_per_lot"]
        assert isinstance(equity, Decimal) and isinstance(risk_pct, Decimal)
        assert isinstance(mult, Decimal) and isinstance(lev, Decimal)
        assert isinstance(slip, Decimal) and isinstance(comm, Decimal)
        sizing = size_position(
            instrument,
            side=side,
            entry=entry,
            stop=stop,
            equity=usd(str(equity)),
            risk_pct=risk_pct,
            multiplier=mult,
            max_leverage=lev,
            slippage_pips=slip,
            commission_per_lot=comm,
            min_stop_pips=D("1.0"),
        )
        with localcontext() as ctx:
            ctx.prec = 60
            exit_price = stop - side.sign * slip * instrument.pip_size
            rate = D(1) if instrument.quote == "USD" else D(1) / exit_price
            per_unit = side.sign * (entry - exit_price) * rate + 2 * comm / 100_000
            realised = sizing.units * per_unit
            budget = equity * risk_pct / 100 * mult
            notional = sizing.units * entry * (D(1) if instrument.quote == "USD" else 1 / entry)
            assert realised <= budget
            assert notional <= lev * equity
        assert sizing.units % instrument.unit_step == 0
        assert sizing.units == 0 or sizing.units >= instrument.min_units


@pytest.mark.parametrize("seed", range(10))
def test_matches_the_research_float_formula(seed: int) -> None:
    rng = random.Random(1000 + seed)
    for _ in range(200):
        case = _random_case(rng)
        instrument = case["instrument"]
        assert isinstance(instrument, Instrument)
        side, entry, stop = case["side"], case["entry"], case["stop"]
        assert isinstance(side, Side)
        assert isinstance(entry, Decimal) and isinstance(stop, Decimal)
        equity, risk_pct = case["equity"], case["risk_pct"]
        lev, slip, comm = case["max_leverage"], case["slippage_pips"], case["commission_per_lot"]
        assert isinstance(equity, Decimal) and isinstance(risk_pct, Decimal)
        assert isinstance(lev, Decimal)
        assert isinstance(slip, Decimal) and isinstance(comm, Decimal)

        per_unit = stop_out_loss_per_unit(
            instrument,
            "USD",
            side=side,
            entry=entry,
            stop=stop,
            slippage_pips=slip,
            commission_per_lot=comm,
        )
        rate = research.quote_to_account(instrument, "USD")
        float_per_unit = research.stop_out_loss_per_unit(
            float(entry),
            float(stop),
            slippage=float(slip * instrument.pip_size),
            commission_per_unit=float(comm) / 100_000,
            rate=rate,
        )
        assert float(per_unit) == pytest.approx(float_per_unit, rel=1e-9)

        notional = notional_per_unit(instrument, "USD", entry)
        units = min(
            units_for_risk(equity * risk_pct / 100, per_unit, unit_step=instrument.unit_step),
            units_for_leverage(equity, lev, notional, unit_step=instrument.unit_step),
        )
        float_units = research.position_units(
            float(equity),
            float(risk_pct),
            float_per_unit,
            notional_per_unit=float(entry) * rate(float(entry)),
            max_leverage=float(lev),
            unit_step=instrument.unit_step,
        )
        # Research rounds up within 1e-9 of a whole step to absorb float noise.
        assert abs(units - float_units) <= instrument.unit_step
