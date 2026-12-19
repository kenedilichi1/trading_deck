"""Parity: the replay (the desk's whole pipeline on the paper broker, minute by minute) and
the backtest (the engine, bar by bar) trade the same bars.

What must agree exactly: the entry time and side of every trade and how it ended (a stop, a
target, or the exit rule that closed it). What may differ, and by how much:

- The replay first decides after `warmup_bars` bars, where the engine decides from bar 0.
  Only trades the replay could have taken are compared (see `comparable`); the engine's
  earlier trades also leave its balance a little different, which moves its position sizes.
- Stops and targets are hit intrabar. The engine tests them against the strategy bar's high
  and low and fills a stop at the stop price less slippage; the replay sees four quotes per
  minute and fills a stop at the first quote beyond it, less slippage. So a stopped trade
  exits up to STOP_FILL_PIPS worse in the replay (observed: under 1 pip), at a time inside
  the same bar.
- Sizes: the engine and the replay size with the same formula (risk.domain.sizing.size_position).
  Each size is recomputed exactly for its own account's balance. The engine must match to the
  unit; the replay within one 1,000-unit step, because its stop comes from the quote at the
  bar close, tick-rounded, while the engine's comes from the next open's fill.
- P&L is compared per unit (it does not depend on the size) and in total, within
  PNL_TOLERANCE of the engine's gross absolute P&L.
"""

from collections.abc import Sequence
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import pandas as pd
import pytest

from desk.market_data.domain.instrument import get_instrument
from desk.market_data.infrastructure.parquet_store import ParquetBarStore
from desk.operations.application.replay import Replay, ReplaySummary, ReplayTrade
from desk.research.application.backtest import (
    BacktestRun,
    backtest_bars,
    backtest_config,
    read_bars,
)
from desk.research.domain.result import Trade
from desk.risk.domain.policy import RiskPolicy
from desk.risk.domain.sizing import size_position
from desk.shared.domain.primitives import Side
from desk.shared.infrastructure.paths import REPO_ROOT
from desk.strategies.domain.blocks.registry import BLOCKS
from desk.strategies.domain.session import StrategySession
from desk.strategies.domain.spec import StrategySpec, build_strategy, validate_spec
from desk.strategies.infrastructure.spec_file import YamlSpecFiles
from tests.operations.replay_fixtures import ingested_store, m1_history, memory_environments
from tests.risk.risk_fixtures import policy, usd

PIP = 0.0001
STOP_FILL_PIPS = 2.0  # a stop fills this much worse (at most) in the replay
PNL_TOLERANCE = 0.03
LIMIT_SKIPS = frozenset({"daily_limit", "weekly_limit", "kill_switch"})
UNIT_STEP = 1000  # EURUSD's unit step: the size tolerance
START = datetime(2024, 1, 7, tzinfo=UTC)
END = datetime(2030, 1, 1, tzinfo=UTC)
# Loss limits wide enough never to trigger: this test is about trading, not the limits.
POLICY = policy(loss_limits={"daily_pct": "50", "weekly_pct": "60", "max_drawdown_pct": "90"})


def baseline(name: str, **edits: Any) -> StrategySpec:
    raw = YamlSpecFiles().load(REPO_ROOT / "strategies" / "baselines" / f"{name}.yaml")
    assert isinstance(raw, dict)
    for path, value in edits.items():
        node: Any = raw
        *parents, last = path.split("__")
        for key in parents:
            node = node[int(key)] if isinstance(node, list) else node[key]
        node[last] = value
    report = validate_spec(raw, BLOCKS)
    assert report.spec is not None, report.errors
    return report.spec


def exit_kind(reason: str) -> str:
    """The backtest's and the broker's names for how a trade ended, as one."""
    return {"stop": "stop_loss", "stop_gap": "stop_loss", "target": "take_profit"}.get(
        reason, reason
    )


def comparison_start(engine: list[Trade], first_decision: datetime) -> datetime:
    """From when both sides could trade: the replay's first decision, or, if the engine was
    already in a trade then, the moment it left it."""
    cut = first_decision
    for trade in engine:
        if trade.entry_time < cut < trade.exit_time:
            cut = trade.exit_time
    return cut


def comparable(
    engine: list[Trade], replay: list[ReplayTrade], first_decision: datetime
) -> tuple[list[Trade], list[ReplayTrade]]:
    """The trades both sides could have taken: those entered from the comparison start on."""
    cut = comparison_start(engine, first_decision)
    return (
        [t for t in engine if t.entry_time >= cut],
        [t for t in replay if t.entry_time >= cut],
    )


def balance_before(trades: Sequence[Trade | ReplayTrade], moment: datetime) -> float:
    """The account's balance (from 10,000) when the trade entered at `moment` was sized: the
    P&L of every trade that had closed by then."""
    total = 10_000.0
    for t in trades:
        if t.exit_time <= moment:
            total += float(t.pnl.amount) if isinstance(t, ReplayTrade) else t.pnl
    return total


def expected_units(
    side: Side,
    entry: float,
    stop: float,
    trades: Sequence[Trade | ReplayTrade],
    trade: Trade | ReplayTrade,
) -> int:
    """The risk manager's size for a trade, from the balance when it entered."""
    return size_position(
        get_instrument("EURUSD"),
        side=side,
        entry=Decimal(repr(round(entry, 10))),
        stop=Decimal(repr(round(stop, 10))),
        equity=usd(str(round(balance_before(trades, trade.entry_time), 10))),
        risk_pct=POLICY.per_trade.risk_pct,
        multiplier=Decimal(1),
        max_leverage=POLICY.leverage.max_leverage or Decimal(30),
        slippage_pips=Decimal("0.2"),
        commission_per_lot=Decimal("3.5"),
        min_stop_pips=Decimal(0),
    ).units


def run_both(
    spec: StrategySpec, store: ParquetBarStore, tmp_path: Path, risk: RiskPolicy = POLICY
) -> tuple[BacktestRun, ReplaySummary, StrategySession, pd.DataFrame]:
    bars = read_bars(store, "EURUSD", spec, START, END)
    engine = backtest_bars(spec, bars, "EURUSD", BLOCKS, backtest_config(risk), policy=risk)
    session = StrategySession(
        build_strategy(spec, BLOCKS), get_instrument("EURUSD"), spec.timeframe
    )
    replay = Replay(
        session=session,
        policy=risk,
        store=store,
        open_environment=memory_environments(tmp_path),
    )
    summary = replay.run(START, END, account_id="parity", balance=usd(10_000))
    return engine, summary, session, bars


def assert_parity(
    spec: StrategySpec,
    store: ParquetBarStore,
    tmp_path: Path,
    *,
    at_least: int,
    risk: RiskPolicy = POLICY,
    blocked_at_least: int = 0,
) -> None:
    run, summary, session, bars = run_both(spec, store, tmp_path, risk)
    engine = list(run.result.trades)
    all_replay = list(summary.trades)
    duration = spec.timeframe.duration
    first_decision = pd.Timestamp(bars.index[session.warmup_bars - 1]).to_pydatetime() + duration
    want, got = comparable(engine, list(summary.trades), first_decision)

    cut = comparison_start(engine, first_decision)
    # The signals the loss limits blocked, from the comparison start on: the same in both.
    blocked = [
        s for s in run.result.skipped if s.reason in LIMIT_SKIPS and s.signal_time + duration >= cut
    ]
    assert len(blocked) >= blocked_at_least
    if blocked_at_least == 0:
        # The desk traded freely: every signal was approved and no loss limit was hit.
        assert set(summary.decisions) == {"taken"}
        assert "loss_limit_hit" not in summary.events
        assert not blocked
    else:
        assert not any(s.reason == "kill_switch" for s in blocked)
        assert {s.reason for s in blocked} == {"daily_limit"}
        assert summary.events["loss_limit_hit"] >= len(blocked)
        if cut == first_decision:  # nothing before the window: every blocked signal is in it
            assert summary.decisions["blocked_by_risk"] == len(blocked)
        assert summary.decisions["blocked_by_risk"] == summary.events["loss_limit_hit"]
        # Replay decisions that fall before the comparison start are not in the window.
        assert set(summary.decisions) <= {"taken", "blocked_by_risk"}

    # Same trades: entry time, side, and how each ended. (The engine closes a trade still open
    # on its last bar as end_of_data; the replay leaves it open, so that one is not compared.)
    want = [t for t in want if t.exit_reason != "end_of_data"]
    assert len(want) >= at_least, f"only {len(want)} comparable trades: the test would prove little"
    assert [(t.entry_time, t.side) for t in got] == [(t.entry_time, t.side) for t in want]
    assert [t.exit_reason for t in got] == [exit_kind(t.exit_reason) for t in want]

    gross = 0.0
    net_gap = 0.0
    for a, b in zip(want, got, strict=True):
        stopped = b.exit_reason == "stop_loss"
        # Entry: the same open, the same slippage; only the 5-digit grid differs.
        assert float(b.entry_price) == pytest.approx(a.entry_price, abs=1e-5)
        # Exit time: a market exit is at the same open; a stop or target is inside the bar.
        if b.exit_reason in ("stop_loss", "take_profit"):
            assert a.exit_time <= b.exit_time < a.exit_time + duration
        else:
            assert b.exit_time == a.exit_time
        # Exit price: a target and a market exit match; a stop may fill a little worse.
        worse = (a.exit_price - float(b.exit_price)) * a.side.sign
        if stopped:
            assert -1e-5 <= worse <= STOP_FILL_PIPS * PIP
        else:
            assert abs(worse) <= 1e-5
        # Size: both sides size with risk.domain.sizing.size_position, so each is recomputed
        # exactly for its own account (the engine also took the trades before the replay's
        # warm-up, so the balances differ). The engine must match to the unit; the replay
        # may differ by one unit step, because its stop comes from the quote at the close,
        # tick-rounded, while the engine's comes from the next open's fill.
        assert a.units == expected_units(a.side, a.entry_price, a.initial_stop, engine, a)
        replay_size = expected_units(a.side, float(b.entry_price), a.initial_stop, all_replay, b)
        assert abs(b.units - replay_size) <= UNIT_STEP
        # P&L per unit.
        per_unit = float(b.pnl.amount) / b.units - a.pnl / a.units
        assert abs(per_unit) <= (STOP_FILL_PIPS * PIP if stopped else 2 * PIP)
        gross += abs(a.pnl)
        net_gap += float(b.pnl.amount) - a.pnl
    assert abs(net_gap) <= PNL_TOLERANCE * gross, (net_gap, gross)


@pytest.fixture(scope="module")
def london_store(tmp_path_factory: pytest.TempPathFactory) -> ParquetBarStore:
    return ingested_store(tmp_path_factory.mktemp("london"), m1_history(40, seed=1))


@pytest.fixture(scope="module")
def ema_store(tmp_path_factory: pytest.TempPathFactory) -> ParquetBarStore:
    return ingested_store(tmp_path_factory.mktemp("ema"), m1_history(70, seed=3))


def test_london_breakout_replays_as_the_backtest_trades(
    london_store: ParquetBarStore, tmp_path: Path
) -> None:
    assert_parity(baseline("london_breakout"), london_store, tmp_path, at_least=10)


def test_ema_crossover_replays_as_the_backtest_trades(
    ema_store: ParquetBarStore, tmp_path: Path
) -> None:
    # The baseline on H1 bars, with its trend filter shortened (SMA 50, not 200) and the EMAs
    # at 10/40 (inside their tunable ranges), so that ten weeks of history warm it up (603
    # bars) and leave room to trade. The blocks and the exit rule are the baseline's.
    spec = baseline(
        "ema_crossover",
        timeframe="H1",
        entry__params__fast=10,
        entry__params__slow=40,
        filters__0__params__period=50,
    )
    assert_parity(spec, ema_store, tmp_path, at_least=4)


# A daily limit just under one stop-out's loss (0.5% risk): after a losing trade, and when an
# open trade's mark-to-market loss reaches it, the rest of the trade date is closed to new
# entries. The two must block the same signals and still trade alike. A limit compares equity
# with a threshold, so a breach decided by a few dollars of mark-to-market could flip between
# the loops (the replay marks the broker's first quote after the close, the engine the bar's
# close); 0.45% on this data has no such near tie (0.3 to 0.35 and 0.49 to 0.5 do, and diverge).
DAILY = policy(loss_limits={"daily_pct": "0.45", "weekly_pct": "50", "max_drawdown_pct": "90"})


def test_ema_crossover_blocks_the_same_entries_when_a_daily_limit_triggers(
    ema_store: ParquetBarStore, tmp_path: Path
) -> None:
    spec = baseline(
        "ema_crossover",
        timeframe="H1",
        entry__params__fast=10,
        entry__params__slow=40,
        filters__0__params__period=50,
    )
    assert_parity(spec, ema_store, tmp_path, at_least=3, risk=DAILY, blocked_at_least=1)
