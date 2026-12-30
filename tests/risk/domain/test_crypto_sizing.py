"""Pure Decimal crypto position sizing tests."""

import random
from decimal import Decimal, localcontext

import pytest

from desk.market_data.domain.instrument import CRYPTO_INSTRUMENTS, INSTRUMENTS, Instrument
from desk.risk.domain.crypto_sizing import (
    CryptoSizing,
    crypto_stop_out_loss_per_unit,
    size_crypto_position,
)
from desk.risk.domain.sizing import UnsupportedConversion, quote_to_account_rate
from desk.shared.domain.money import Money
from desk.shared.domain.primitives import Side

BTCUSDT = CRYPTO_INSTRUMENTS["BTCUSDT"]
ETHUSDT = CRYPTO_INSTRUMENTS["ETHUSDT"]
BTCUSDT_SPOT = CRYPTO_INSTRUMENTS["BTCUSDT_SPOT"]
ETHUSDT_SPOT = CRYPTO_INSTRUMENTS["ETHUSDT_SPOT"]
EURUSD = INSTRUMENTS["EURUSD"]

D = Decimal


def usdt(amount: str | int) -> Money:
    return Money(amount=D(amount), currency="USDT")


def size_btc(
    *,
    instrument: Instrument = BTCUSDT,
    side: Side = Side.BUY,
    entry: str = "100000",
    stop: str = "98000",
    equity: str = "10000",
    risk_pct: str = "1",
    multiplier: str = "1",
    max_leverage: str = "3",
    slippage_bps: str = "5",
    entry_fee_rate: str = "0.00055",
    exit_fee_rate: str = "0.00055",
    min_stop_pct: str = "0.1",
) -> CryptoSizing:
    return size_crypto_position(
        instrument,
        side=side,
        entry=D(entry),
        stop=D(stop),
        equity=usdt(equity),
        risk_pct=D(risk_pct),
        multiplier=D(multiplier),
        max_leverage=D(max_leverage),
        slippage_bps=D(slippage_bps),
        entry_fee_rate=D(entry_fee_rate),
        exit_fee_rate=D(exit_fee_rate),
        min_stop_pct=D(min_stop_pct),
    )


# --- crypto_stop_out_loss_per_unit ----------------------------------------------------------


def test_stop_out_loss_long_includes_distance_slippage_and_both_fees() -> None:
    # entry=100000, stop=98000, slippage=5 bps -> exit = 98000 * (1 - 0.0005) = 97951
    # price_loss = 100000 - 97951 = 2049
    # entry_fee = 100000 * 0.00055 = 55
    # exit_fee = 97951 * 0.00055 = 53.87305
    # total = 2049 + 108.87305 = 2157.87305
    got = crypto_stop_out_loss_per_unit(
        BTCUSDT,
        "USDT",
        side=Side.BUY,
        entry=D("100000"),
        stop=D("98000"),
        slippage_bps=D("5"),
        entry_fee_rate=D("0.00055"),
        exit_fee_rate=D("0.00055"),
    )
    assert got == D("2157.87305")


def test_stop_out_loss_short_slips_upward() -> None:
    # entry=100000, stop=102000, slippage=10 bps -> exit = 102000 * (1 + 0.001) = 102102
    # price_loss = -1 * (100000 - 102102) = 2102
    # fees = 100000 * 0.0002 + 102102 * 0.00055 = 20 + 56.1561 = 76.1561
    # total = 2178.1561
    got = crypto_stop_out_loss_per_unit(
        BTCUSDT,
        "USDT",
        side=Side.SELL,
        entry=D("100000"),
        stop=D("102000"),
        slippage_bps=D("10"),
        entry_fee_rate=D("0.0002"),
        exit_fee_rate=D("0.00055"),
    )
    assert got == D("2178.1561")


def test_stop_out_loss_converts_when_base_is_account_currency_and_rounds_up() -> None:
    got = crypto_stop_out_loss_per_unit(
        BTCUSDT,
        "BTC",
        side=Side.BUY,
        entry=D("100000"),
        stop=D("98000"),
        slippage_bps=D("5"),
        entry_fee_rate=D("0.00055"),
        exit_fee_rate=D("0.00055"),
    )
    with localcontext() as ctx:
        ctx.prec = 60
        exit_price = D("98000") * (D(1) - D("5") / D(10_000))
        exact = (
            (D("100000") - exit_price) + (D("100000") * D("0.00055") + exit_price * D("0.00055"))
        ) / exit_price
    assert got >= exact
    assert got - exact < D("1e-25")


def test_stop_out_loss_refuses_unsupported_currency_conversion() -> None:
    with pytest.raises(UnsupportedConversion):
        crypto_stop_out_loss_per_unit(
            BTCUSDT,
            "EUR",
            side=Side.BUY,
            entry=D("100000"),
            stop=D("98000"),
            slippage_bps=D("5"),
            entry_fee_rate=D("0.00055"),
            exit_fee_rate=D("0.00055"),
        )


def test_stop_out_loss_rejects_non_positive_exit_price() -> None:
    with pytest.raises(ValueError, match="exit_price"):
        crypto_stop_out_loss_per_unit(
            BTCUSDT,
            "USDT",
            side=Side.BUY,
            entry=D("100000"),
            stop=D("98000"),
            slippage_bps=D("10000"),  # 100% slippage -> exit_price == 0
            entry_fee_rate=D("0"),
            exit_fee_rate=D("0"),
        )


# --- size_crypto_position -------------------------------------------------------------------


def test_size_crypto_position_snaps_to_qty_step_and_respects_budget() -> None:
    # budget = 10000 * 1 / 100 * 1 = 100 USDT
    # loss_per_unit = 2157.87305 -> 100 / 2157.87305 = 0.0463419... -> floor to 0.0001 = 0.0463
    sizing = size_btc()
    assert sizing.rejection is None
    assert sizing.qty == D("0.0463")
    assert sizing.loss_per_unit == D("2157.87305")
    assert sizing.budget == D("100")
    assert not sizing.capped_by_leverage
    assert BTCUSDT.is_valid_qty(sizing.qty)
    assert sizing.qty * sizing.loss_per_unit <= sizing.budget


def test_size_crypto_position_works_for_crypto_spot_and_short() -> None:
    sizing = size_btc(
        instrument=BTCUSDT_SPOT,
        side=Side.SELL,
        entry="100000",
        stop="102000",
        equity="10000",
        risk_pct="0.5",
        max_leverage="1",
        slippage_bps="5",
        entry_fee_rate="0.001",
        exit_fee_rate="0.001",
    )
    assert sizing.rejection is None
    assert sizing.qty > 0
    assert BTCUSDT_SPOT.is_valid_qty(sizing.qty)
    assert sizing.qty * sizing.loss_per_unit <= sizing.budget


def test_size_crypto_position_caps_by_leverage() -> None:
    # Tight stop (0.2% = 200 USDT) with 5% risk -> risk wants ~2.2 BTC,
    # but max_leverage=2 on 10,000 USDT = 20,000 USDT -> 0.200 BTC.
    sizing = size_btc(
        entry="100000",
        stop="99800",
        equity="10000",
        risk_pct="5",
        max_leverage="2",
    )
    assert sizing.rejection is None
    assert sizing.qty == D("0.200")
    assert sizing.capped_by_leverage
    assert sizing.qty * D("100000") <= D("2") * D("10000")


def test_size_crypto_position_multiplier_shrinks_budget() -> None:
    full = size_btc(multiplier="1")
    half = size_btc(multiplier="0.5")
    assert half.budget == D("50")
    assert half.qty == D("0.0231")
    assert half.qty < full.qty


def test_size_crypto_position_rejects_wrong_side_stop() -> None:
    sizing = size_btc(side=Side.BUY, entry="100000", stop="100500")
    assert sizing.qty == D(0)
    assert sizing.rejection is not None
    assert "wrong side" in sizing.rejection

    sizing_equal = size_btc(side=Side.SELL, entry="100000", stop="100000")
    assert sizing_equal.qty == D(0)
    assert sizing_equal.rejection is not None


def test_size_crypto_position_rejects_stop_too_close() -> None:
    # 0.05% distance < default min_stop_pct=0.1%
    sizing = size_btc(entry="100000", stop="99950", min_stop_pct="0.1")
    assert sizing.qty == D(0)
    assert sizing.rejection is not None
    assert "min_stop_pct" in sizing.rejection

    # Exactly 0.1% is accepted
    exact = size_btc(entry="100000", stop="99900", min_stop_pct="0.1")
    assert exact.rejection is None
    assert exact.qty > 0


def test_size_crypto_position_rejects_non_positive_equity_or_zero_budget() -> None:
    zero_eq = size_btc(equity="0")
    assert zero_eq.qty == D(0)
    assert zero_eq.rejection is not None

    neg_eq = size_btc(equity="-100")
    assert neg_eq.qty == D(0)
    assert neg_eq.rejection is not None

    zero_mult = size_btc(multiplier="0")
    assert zero_mult.qty == D(0)
    assert zero_mult.budget == D(0)
    assert zero_mult.rejection is not None


def test_size_crypto_position_rejects_qty_below_min_qty() -> None:
    # budget = 10 * 1% = 0.1 USDT; loss_per_unit ~ 2157.87 -> qty = 0 < min_qty 0.0001
    sizing = size_btc(equity="10", risk_pct="1")
    assert sizing.qty == D(0)
    assert sizing.rejection is not None
    assert "min_qty" in sizing.rejection


def test_size_crypto_position_rejects_fx_instrument_and_missing_qty_bounds() -> None:
    with pytest.raises(ValueError, match="crypto"):
        size_btc(instrument=EURUSD)

    bad_crypto = Instrument(
        symbol="BADUSDT",
        base="BAD",
        quote="USDT",
        digits=2,
        pip_size=D("0.01"),
        min_units=1,
        unit_step=1,
        market_kind="crypto_perp",
        min_qty=None,
        qty_step=None,
    )
    with pytest.raises(ValueError, match="min_qty"):
        size_btc(instrument=bad_crypto)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("multiplier", "-0.01"),
        ("multiplier", "1.01"),
        ("risk_pct", "0"),
        ("risk_pct", "-1"),
        ("max_leverage", "0"),
        ("max_leverage", "-2"),
        ("entry", "0"),
        ("entry", "-100"),
        ("stop", "0"),
        ("stop", "-100"),
        ("slippage_bps", "-1"),
        ("entry_fee_rate", "-0.0001"),
        ("exit_fee_rate", "-0.0001"),
        ("min_stop_pct", "-0.1"),
    ],
)
def test_size_crypto_position_validates_inputs_fail_closed(field: str, value: str) -> None:
    kwargs: dict[str, str] = {field: value}
    with pytest.raises(ValueError):
        size_btc(**kwargs)  # type: ignore[arg-type]


# --- randomized invariants ------------------------------------------------------------------


@pytest.mark.parametrize("seed", range(10))
def test_crypto_sizing_invariants_hold_across_random_inputs(seed: int) -> None:
    rng = random.Random(seed)
    instruments = [BTCUSDT, ETHUSDT, BTCUSDT_SPOT, ETHUSDT_SPOT]
    for _ in range(100):
        instrument = rng.choice(instruments)
        side = rng.choice([Side.BUY, Side.SELL])
        base_price = D("60000") if instrument.base == "BTC" else D("3000")
        entry = (base_price * D(rng.randint(500, 2000)) / D(1000)).quantize(instrument.tick)
        stop_pct = D(rng.randint(10, 1500)) / D(10_000)  # 0.1% to 15%
        stop = (entry * (D(1) - side.sign * stop_pct)).quantize(instrument.tick)
        if stop <= 0:
            continue
        equity = D(rng.randint(5000, 50_000_000)) / D(100)
        risk_pct = D(rng.randint(1, 300)) / D(100)
        multiplier = D(rng.randint(0, 100)) / D(100)
        max_leverage = D(rng.choice([1, 2, 3, 5, 10]))
        slippage_bps = D(rng.randint(0, 50))
        entry_fee_rate = D(rng.randint(0, 20)) / D(10_000)
        exit_fee_rate = D(rng.randint(0, 20)) / D(10_000)

        sizing = size_crypto_position(
            instrument,
            side=side,
            entry=entry,
            stop=stop,
            equity=usdt(str(equity)),
            risk_pct=risk_pct,
            multiplier=multiplier,
            max_leverage=max_leverage,
            slippage_bps=slippage_bps,
            entry_fee_rate=entry_fee_rate,
            exit_fee_rate=exit_fee_rate,
            min_stop_pct=D("0.1"),
        )

        rate = quote_to_account_rate(instrument, "USDT", entry)
        if sizing.rejection is None:
            assert sizing.qty > 0
            assert instrument.is_valid_qty(sizing.qty)
            assert sizing.qty * sizing.loss_per_unit <= sizing.budget
            assert sizing.qty * entry * rate <= max_leverage * equity
            with localcontext() as ctx:
                ctx.prec = 60
                exit_price = stop * (D(1) - side.sign * slippage_bps / D(10_000))
                exact_loss = (
                    side.sign * (entry - exit_price)
                    + entry * entry_fee_rate
                    + exit_price * exit_fee_rate
                )
                assert sizing.qty * exact_loss <= equity * risk_pct / D(100) * multiplier
        else:
            assert sizing.qty == D(0)


# --- QA adversarial edge cases --------------------------------------------------------------


@pytest.mark.parametrize(
    ("field", "value"),
    [
        (field, bad)
        for field in (
            "multiplier",
            "risk_pct",
            "max_leverage",
            "entry",
            "stop",
            "slippage_bps",
            "entry_fee_rate",
            "exit_fee_rate",
            "min_stop_pct",
        )
        for bad in ("NaN", "Infinity", "-Infinity")
    ],
)
def test_size_crypto_position_rejects_non_finite_decimals(field: str, value: str) -> None:
    kwargs: dict[str, str] = {field: value}
    with pytest.raises(ValueError):
        size_btc(**kwargs)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("field", "value"),
    [
        (field, bad)
        for field in ("entry", "stop", "slippage_bps", "entry_fee_rate", "exit_fee_rate")
        for bad in ("NaN", "Infinity", "-Infinity", "-1")
    ]
    + [("entry", "0"), ("stop", "0")],
)
def test_stop_out_loss_rejects_non_finite_or_invalid_decimals(field: str, value: str) -> None:
    kwargs: dict[str, Decimal] = {
        "entry": D("100000"),
        "stop": D("98000"),
        "slippage_bps": D("5"),
        "entry_fee_rate": D("0.00055"),
        "exit_fee_rate": D("0.00055"),
    }
    kwargs[field] = D(value)
    with pytest.raises(ValueError):
        crypto_stop_out_loss_per_unit(BTCUSDT, "USDT", side=Side.BUY, **kwargs)


def test_slippage_above_10000_bps_rejected_for_long_but_valid_for_short() -> None:
    with pytest.raises(ValueError, match="exit_price"):
        size_btc(side=Side.BUY, slippage_bps="10001")
    with pytest.raises(ValueError, match="exit_price"):
        size_btc(side=Side.BUY, slippage_bps="25000")

    # For SELL, exit_price = stop * (1 + slippage_rate) > 0 even at 10_000 bps.
    short_sizing = size_btc(
        side=Side.SELL,
        entry="100000",
        stop="102000",
        equity="1000000",
        risk_pct="50",
        slippage_bps="10000",
    )
    assert short_sizing.rejection is None
    assert short_sizing.qty > 0
    assert short_sizing.qty * short_sizing.loss_per_unit <= short_sizing.budget


def test_tiny_equity_just_below_min_qty_boundary_is_rejected() -> None:
    # With zero fees/slippage, entry=100000, stop=90000 -> loss_per_unit = 10000.
    # min_qty = 0.0001 -> minimum required budget = 1 USDT.
    # At risk_pct = 1%, equity = 99.99 -> budget = 0.9999 -> qty = 0 < min_qty.
    below = size_btc(
        entry="100000",
        stop="90000",
        equity="99.99",
        risk_pct="1",
        slippage_bps="0",
        entry_fee_rate="0",
        exit_fee_rate="0",
    )
    assert below.qty == D(0)
    assert below.rejection is not None
    assert "min_qty" in below.rejection

    at_boundary = size_btc(
        entry="100000",
        stop="90000",
        equity="100.00",
        risk_pct="1",
        slippage_bps="0",
        entry_fee_rate="0",
        exit_fee_rate="0",
    )
    assert at_boundary.rejection is None
    assert at_boundary.qty == D("0.0001")


def test_repeating_decimals_preserve_budget_and_leverage_invariants() -> None:
    third = D(1) / D(3)
    seventh = D(1) / D(7)
    entry = D("33333") + third
    stop_long = D("32000") + seventh
    stop_short = D("34666") + seventh
    equity = D("10000") + third
    risk_pct = D("1") + third
    multiplier = D(2) / D(3)
    max_leverage = D("1") + third
    slippage_bps = D("5") + third
    entry_fee = D("1") / D("1800")
    exit_fee = D("1") / D("1700")

    for side, stop in ((Side.BUY, stop_long), (Side.SELL, stop_short)):
        sizing = size_crypto_position(
            BTCUSDT,
            side=side,
            entry=entry,
            stop=stop,
            equity=Money(amount=equity, currency="USDT"),
            risk_pct=risk_pct,
            multiplier=multiplier,
            max_leverage=max_leverage,
            slippage_bps=slippage_bps,
            entry_fee_rate=entry_fee,
            exit_fee_rate=exit_fee,
        )
        assert sizing.rejection is None
        assert sizing.qty > 0
        assert BTCUSDT.is_valid_qty(sizing.qty)
        assert sizing.qty * sizing.loss_per_unit <= sizing.budget
        assert sizing.qty * entry <= max_leverage * equity
        with localcontext() as ctx:
            ctx.prec = 60
            exit_price = stop * (D(1) - side.sign * slippage_bps / D(10_000))
            exact_loss = (
                side.sign * (entry - exit_price) + entry * entry_fee + exit_price * exit_fee
            )
            exact_budget = equity * risk_pct / D(100) * multiplier
            assert sizing.qty * exact_loss <= exact_budget
