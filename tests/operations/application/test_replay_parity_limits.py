"""Parity of the daily loss limit between the replay and the backtest, on bars built so that
no decision depends on a near tie.

A long entered on Monday is stopped out by a 150-pip gap on Tuesday at 10:00 UTC, a loss of
about 3.5% against the policy's 2% daily limit (and its 5% weekly one). Entries signalled
later on Tuesday must be blocked by both, and Wednesday's, on the next trade date, taken by
both. The tests assert how far equity is from each threshold, so that data changed to sit
near one fails loudly instead of flipping a decision between the loops."""

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from desk.journal.domain.decision import Decision
from desk.market_data.domain.bar import Timeframe
from desk.market_data.domain.instrument import INSTRUMENTS
from desk.market_data.infrastructure.parquet_store import ParquetBarStore
from desk.operations.application.replay import Replay, ReplayEnvironment
from desk.research.application.backtest import backtest_config
from desk.research.domain.engine import run_backtest
from desk.risk.domain.policy import RiskPolicy
from desk.shared.domain.money import Money
from desk.shared.domain.primitives import Side
from desk.strategies.domain.blocks.base import Entries, MarketContext
from desk.strategies.domain.session import StrategySession
from desk.trading.domain.intent import client_id_for
from tests.operations.replay_fixtures import ingested_store, m1_history, memory_environments
from tests.research.domain.test_engine import make_strategy
from tests.risk.risk_fixtures import policy, usd
from tests.strategies.domain.test_session import fake_registry

EURUSD = INSTRUMENTS["EURUSD"]
START = datetime(2024, 1, 7, tzinfo=UTC)
END = datetime(2030, 1, 1, tzinfo=UTC)
GAP_AT = pd.Timestamp("2024-01-09 10:00", tz="UTC")  # Tuesday; the trade date rolls at 22:00
GAP = 0.0150
BALANCE = Decimal(10_000)
DAILY_PCT, WEEKLY_PCT = Decimal(2), Decimal(5)
# Equity must be at least this far (account currency) from a limit's threshold wherever the
# limit decides something: 0.5% of the starting balance.
MIN_DISTANCE = Decimal(50)
RISK = policy(loss_limits={"daily_pct": "2", "weekly_pct": "5", "max_drawdown_pct": "10"})


class HourEntry:
    """Long at the close of the bars opening at 08:00, 12:00 and 15:00 UTC: no state, so the
    same signals come from the backtest's whole frame and the replay's windows."""

    def entries(self, ctx: MarketContext) -> Entries:
        hours = pd.DatetimeIndex(ctx.bars.index).hour
        long = np.isin(hours, [8, 12, 15])
        return Entries(long=long, short=np.zeros(len(long), dtype=np.bool_))


def gapped_minutes() -> pd.DataFrame:
    """Four sessions of flat 1.1000 (1 pip spread); from Tuesday 10:00 UTC, 150 pips lower."""
    frame = m1_history(4, volatility=0.0)
    columns = [c for c in frame.columns if c.startswith(("bid_", "ask_"))]
    frame.loc[frame.index >= GAP_AT, columns] -= GAP
    return frame


@pytest.fixture(scope="module")
def store(tmp_path_factory: pytest.TempPathFactory) -> ParquetBarStore:
    return ingested_store(tmp_path_factory.mktemp("gap"), gapped_minutes())


def at(day: str, hour: int) -> datetime:
    return datetime.fromisoformat(day).replace(hour=hour, tzinfo=UTC)


def distance_below(threshold: Decimal, equity: Decimal) -> Decimal:
    """How far under the threshold the equity is (negative if above it)."""
    return threshold - equity


def test_a_wide_gap_loss_blocks_the_same_entries_in_the_replay_and_the_backtest(
    store: ParquetBarStore, tmp_path: Path
) -> None:
    strategy = make_strategy(HourEntry())
    bars = store.read("EURUSD", Timeframe.H1, START, END)
    engine = run_backtest(strategy, bars, EURUSD, backtest_config(RISK), policy=RISK)

    session = StrategySession(
        strategy, EURUSD, Timeframe.H1, registry=fake_registry(strategy, {"entry": 0})
    )
    blocked_times = [at("2024-01-09", 12), at("2024-01-09", 15)]
    made: list[ReplayEnvironment] = []
    inner = memory_environments(tmp_path, made)
    journaled: dict[datetime, Decision | None] = {}

    @contextmanager
    def open_environment(
        account_id: str, balance: Money, slippage_pips: Decimal, commission_per_lot: Decimal
    ) -> Iterator[ReplayEnvironment]:
        with inner(account_id, balance, slippage_pips, commission_per_lot) as env:
            yield env
            for t in blocked_times:  # read before the environment closes its database
                journaled[t] = env.journal.get_decision(
                    client_id_for(account_id, "scripted", t, Side.BUY)
                )

    summary = Replay(
        session=session,
        policy=RISK,
        store=store,
        open_environment=open_environment,
    ).run(START, END, account_id="parity", balance=usd(10_000))

    # The same signals are blocked: Tuesday's 12:00 and 15:00 ones, by the daily limit.
    limited = [s for s in engine.skipped if s.reason not in ("in_position",)]
    assert [(s.signal_time, s.reason) for s in limited] == [
        (t, "daily_limit") for t in blocked_times
    ]
    assert [b.limit for b in engine.breaches] == ["daily"]
    for decision in journaled.values():
        assert decision is not None and decision.outcome == "blocked_by_risk"
        assert decision.risk.reasons[0].startswith("daily loss limit")
    assert summary.decisions == {"taken": 2, "blocked_by_risk": 2}
    assert summary.events["loss_limit_hit"] == 2
    assert "kill_switch_engaged" not in summary.events

    # The same trades: Monday's, stopped through the gap, and Wednesday's, on the next date.
    assert [(t.entry_time, t.exit_time.date(), t.exit_reason) for t in engine.trades] == [
        (at("2024-01-08", 9), date(2024, 1, 9), "stop_gap"),
        (at("2024-01-10", 9), date(2024, 1, 11), "end_of_data"),
    ]
    gapped = summary.trades[0]
    assert (gapped.entry_time, gapped.exit_reason) == (at("2024-01-08", 9), "stop_loss")
    assert gapped.exit_time == GAP_AT
    assert summary.open_positions == 1  # Wednesday's, still open at the end

    # Neither decision is near a tie. Equity after the gap (the loss is realised) against
    # the day's threshold, and against the week's, on both sides.
    for loss in (Decimal(str(-engine.trades[0].pnl)), -gapped.pnl.amount):
        equity = BALANCE - loss
        assert loss / BALANCE * 100 >= DAILY_PCT + 1  # the loss overshoots the limit by 1 point
        assert distance_below(BALANCE * (100 - DAILY_PCT) / 100, equity) >= MIN_DISTANCE
        assert equity - BALANCE * (100 - WEEKLY_PCT) / 100 >= MIN_DISTANCE  # weekly: far above


def test_the_distance_check_fails_loudly_for_a_near_tie() -> None:
    near = BALANCE * (100 - DAILY_PCT) / 100 - Decimal(1)
    with pytest.raises(AssertionError):
        assert distance_below(BALANCE * (100 - DAILY_PCT) / 100, near) >= MIN_DISTANCE


def test_the_policy_in_use_is_the_one_the_distances_assume() -> None:
    assert isinstance(RISK, RiskPolicy)
    limits = RISK.loss_limits
    assert (limits.daily_pct, limits.weekly_pct) == (DAILY_PCT, WEEKLY_PCT)
