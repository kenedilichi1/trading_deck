"""The backtest simulates the risk policy's loss limits the way the live loop does: the
RiskBook is updated with the marked equity at every bar close, and an entry decided at a
close is blocked while a limit is hit. Open positions keep their stops. Hand-crafted bars:
H1 EURUSD from Monday 2024-01-08 00:00 UTC, whose trade date rolls at 22:00 UTC (17:00 New
York); the week rolls at Sunday 22:00 UTC. A 20-pip stop at 1.5% risk loses about 1.5%."""

from datetime import datetime

import pandas as pd

from desk.market_data.domain.instrument import INSTRUMENTS
from desk.research.domain.config import BacktestConfig
from desk.research.domain.engine import run_backtest
from desk.research.domain.result import BacktestResult
from desk.risk.domain.policy import RiskPolicy
from desk.shared.domain.primitives import Side
from desk.strategies.domain.blocks.base import ExitInstruction
from desk.strategies.domain.spec import Strategy, StrategySpec
from tests.bar_fixtures import bars_from_ohlc as _bars_from_ohlc
from tests.fake_blocks import DistanceStop, ScriptedEntry, ScriptedExit, no_change
from tests.risk.risk_fixtures import policy

EURUSD = INSTRUMENTS["EURUSD"]
FLAT = (1.1000, 1.1010, 1.0990, 1.1000)
CRASH = (1.1000, 1.1005, 1.0970, 1.0975)  # an entry-bar low through a 20-pip stop
Row = tuple[float, float, float, float]


def strategy(entry: ScriptedEntry, exit_rule: ScriptedExit | None = None) -> Strategy:
    spec = StrategySpec.model_validate(
        {
            "name": "scripted",
            "version": 1,
            "source": "test",
            "pairs": ["EURUSD"],
            "timeframe": "H1",
            "direction": "both",
            "entry": {"block": "entry"},
            "stop": {"block": "stop"},
            "exits": [{"block": "exit_0"}],
            "tunable": {"entry.params.x": [1, 2]},
        }
    )
    return Strategy(
        spec=spec,
        entry=entry,
        filters=(),
        stop=DistanceStop(0.0020),
        exits=(exit_rule or ScriptedExit(no_change),),
    )


def limits(daily: str, weekly: str, drawdown: str) -> RiskPolicy:
    return policy(
        loss_limits={"daily_pct": daily, "weekly_pct": weekly, "max_drawdown_pct": drawdown}
    )


def backtest(
    bars: pd.DataFrame,
    entry: ScriptedEntry,
    risk: RiskPolicy,
    *,
    risk_pct: float = 1.5,
    exit_rule: ScriptedExit | None = None,
) -> BacktestResult:
    config = BacktestConfig(risk_pct=risk_pct)
    return run_backtest(strategy(entry, exit_rule), bars, EURUSD, config, policy=risk)


MONDAY = "2024-01-08 00:00"


def bars_from_ohlc(rows: list[Row], start: str = MONDAY) -> pd.DataFrame:
    return _bars_from_ohlc(rows, start=start)


def flat_rows(n: int, **overrides: Row) -> list[Row]:
    """n flat bars; `b<k>` keywords replace bar k."""
    out = [FLAT] * n
    for key, row in overrides.items():
        out[int(key[1:])] = row
    return out


def long_at(*i: int) -> ScriptedEntry:
    return ScriptedEntry(long_at=frozenset(i))


def skips(result: BacktestResult, bars: pd.DataFrame) -> list[tuple[int, str]]:
    return [(list(bars.index).index(s.signal_time), s.reason) for s in result.skipped]


def close_of(bars: pd.DataFrame, i: int) -> datetime:
    stamp: pd.Timestamp = bars.index[i] + pd.Timedelta(hours=1)
    return stamp.to_pydatetime()


# --- the daily limit ------------------------------------------------------------------------


def test_a_daily_loss_blocks_entries_until_the_next_trade_date() -> None:
    # Bar 1 stops the first trade out (-1.5% vs a 1% daily limit). Signals at bars 2 and 10
    # fall on the same trade date and are blocked; bar 22 closes at 23:00 UTC, the next
    # trade date, whose baseline is the equity then: that entry is taken.
    bars = bars_from_ohlc(flat_rows(26, b1=CRASH))
    result = backtest(bars, long_at(0, 2, 10, 22), limits("1", "5", "10"))

    assert skips(result, bars) == [(2, "daily_limit"), (10, "daily_limit")]
    assert [t.entry_time for t in result.trades] == [bars.index[1], bars.index[23]]
    assert [t.exit_reason for t in result.trades] == ["stop", "end_of_data"]
    [breach] = result.breaches
    assert breach.limit == "daily"
    assert breach.time == close_of(bars, 1)
    assert breach.equity == result.equity.loc[pd.Timestamp(breach.time)]
    assert breach.equity <= 10_000 * 0.99


def test_without_a_policy_there_are_no_limits() -> None:
    bars = bars_from_ohlc(flat_rows(26, b1=CRASH))
    result = run_backtest(strategy(long_at(0, 2)), bars, EURUSD, BacktestConfig(risk_pct=1.5))
    assert result.skipped == ()
    assert result.breaches == ()
    assert len(result.trades) == 2


def test_a_loss_below_the_daily_limit_blocks_nothing() -> None:
    bars = bars_from_ohlc(flat_rows(26, b1=CRASH))
    result = backtest(bars, long_at(0, 2), limits("2", "5", "10"))
    assert result.skipped == ()
    assert result.breaches == ()
    assert len(result.trades) == 2


def test_the_daily_limit_is_recorded_once_while_the_equity_stays_under_it() -> None:
    bars = bars_from_ohlc(flat_rows(12, b1=CRASH))
    result = backtest(bars, long_at(0), limits("1", "5", "10"))
    assert [b.limit for b in result.breaches] == ["daily"]


# --- the weekly limit -----------------------------------------------------------------------


def weekly_bars() -> pd.DataFrame:
    # Monday 00:00 to Wednesday 01:00 UTC, then the first hours of the next week (Sunday
    # 22:00 UTC, trade date Monday 2024-01-15). Bars 1 and 26 stop out.
    first = bars_from_ohlc(flat_rows(50, b1=CRASH, b26=CRASH))
    second = bars_from_ohlc(flat_rows(4), start="2024-01-14 22:00")
    return pd.concat([first, second])


def test_a_weekly_loss_blocks_entries_across_trade_dates_until_the_next_week() -> None:
    # Two 1.2% losses on two trade dates: each is under the 2% daily limit, together over
    # the 2% weekly one. Bar 30 (same day) and bar 46 (next trade date, daily baseline reset)
    # are blocked; bar 50 closes in the new week and trades.
    bars = weekly_bars()
    result = backtest(bars, long_at(0, 25, 30, 46, 50), limits("2", "2", "10"), risk_pct=1.2)
    assert skips(result, bars) == [(30, "weekly_limit"), (46, "weekly_limit")]
    assert [t.entry_time for t in result.trades] == [bars.index[1], bars.index[26], bars.index[51]]
    [breach] = result.breaches
    assert breach.limit == "weekly"
    assert breach.time == close_of(bars, 26)


# --- the drawdown kill switch ---------------------------------------------------------------


def test_a_drawdown_hit_blocks_every_entry_for_the_rest_of_the_run() -> None:
    # Two 1.5% losses (2.9%) pass the 2.5% drawdown limit, and the weekly one, at bar 26.
    # Later signals, in the same week and in the next, are skipped as kill_switch.
    bars = weekly_bars()
    result = backtest(bars, long_at(0, 25, 30, 46, 50), limits("2", "2.5", "2.5"))
    assert skips(result, bars) == [(30, "kill_switch"), (46, "kill_switch"), (50, "kill_switch")]
    assert len(result.trades) == 2
    assert [(b.limit, b.time) for b in result.breaches] == [
        ("weekly", close_of(bars, 26)),
        ("drawdown", close_of(bars, 26)),
    ]


def test_the_signal_on_the_bar_that_hits_the_drawdown_limit_is_blocked_by_the_kill_switch() -> None:
    # As live: the loop engages the switch when it refreshes the book at the close, before
    # the entry is evaluated, so the kill switch is the first failing check.
    bars = bars_from_ohlc(flat_rows(10, b1=CRASH, b3=CRASH))
    result = backtest(bars, long_at(0, 2, 3, 5), limits("2", "2.5", "2.5"))
    assert len(result.trades) == 2  # the second loss is -1.5% on the day, under 2%
    assert skips(result, bars) == [(3, "kill_switch"), (5, "kill_switch")]
    assert [b.limit for b in result.breaches] == ["daily", "weekly", "drawdown"]


# --- open positions keep their stops --------------------------------------------------------


def test_an_open_position_keeps_its_stop_when_a_limit_is_hit() -> None:
    # The entry bar closes 15 pips down (-1.2%): the 1% daily limit is hit while the trade is
    # open. Nothing closes it: the next bar stops it out at its stop, and a later signal is
    # blocked.
    bars = bars_from_ohlc(
        [
            FLAT,
            (1.1000, 1.1005, 1.0984, 1.0985),
            (1.0985, 1.0990, 1.0970, 1.0975),
            FLAT,
            FLAT,
            FLAT,
        ]
    )
    result = backtest(bars, long_at(0, 3), limits("1", "5", "10"))
    [trade] = result.trades
    assert trade.exit_reason == "stop"
    assert trade.exit_time == bars.index[2]
    assert trade.exit_price == trade.initial_stop - 0.00002
    [breach] = result.breaches
    assert breach.time == close_of(bars, 1)  # hit by the open trade's loss, before the stop
    assert skips(result, bars) == [(3, "daily_limit")]


def test_a_reversal_is_blocked_but_the_open_position_still_exits() -> None:
    close_now = ScriptedExit(
        lambda i, trade: ExitInstruction(close=True) if i == 1 else ExitInstruction()
    )
    bars = bars_from_ohlc([FLAT, (1.1000, 1.1005, 1.0984, 1.0985), FLAT, FLAT, FLAT])
    entry = ScriptedEntry(long_at=frozenset({0}), short_at=frozenset({1}))
    result = backtest(bars, entry, limits("1", "5", "10"), exit_rule=close_now)
    [trade] = result.trades
    assert trade.side is Side.BUY
    assert trade.exit_time == bars.index[2]  # the closing exit filled at the next open
    assert [(s.signal_time, s.side, s.reason) for s in result.skipped] == [
        (bars.index[1], Side.SELL, "daily_limit")
    ]
