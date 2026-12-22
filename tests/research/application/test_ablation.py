"""Tests for the counter-case ablation harness (src/desk/research/application/ablation.py)."""

from datetime import UTC, datetime, timedelta

import numpy as np
import pandas as pd
import pytest

from desk.assessment.domain.config import (
    AssessmentConfig,
    CounterCaseConfig,
    OverextendedConfig,
    TrendAgainstConfig,
)
from desk.assessment.domain.context import AssessmentContext
from desk.market_data.domain.bar import Timeframe
from desk.research.application.ablation import (
    AblationEntry,
    AblationReport,
    format_ablation_markdown,
    run_counter_case_ablation,
)
from desk.research.application.backtest import backtest_bars, backtest_config
from desk.risk.domain.policy import RiskPolicy
from desk.strategies.domain.blocks.registry import BLOCKS
from desk.strategies.domain.signal import Signal
from desk.strategies.domain.spec import StrategySpec
from tests.risk.domain.test_policy import raw_policy

POLICY = RiskPolicy.model_validate(raw_policy())


def _make_spec() -> StrategySpec:
    """Simple fast MA-cross long/short strategy with fixed-pip stop and short time stop."""
    return StrategySpec.model_validate(
        {
            "name": "ablation_test_ma",
            "version": 1,
            "source": "synthetic test strategy",
            "pairs": ["EURUSD"],
            "timeframe": "H4",
            "direction": "long",
            "entry": {"block": "ma_cross", "params": {"fast": 2, "slow": 4, "ma_type": "sma"}},
            "filters": [],
            "stop": {"block": "fixed_pips", "params": {"pips": 30}},
            "exits": [{"block": "time_stop", "params": {"bars": 3}}],
            "tunable": {"stop.params.pips": (10, 50)},
        }
    )


def _bars_from_closes(closes: list[float], *, spread: float = 0.0001) -> pd.DataFrame:
    """Build valid OHLC bid/ask H4 bars from a close sequence.

    Each bar opens at the previous close (first bar opens at its own close) and has a small
    high/low range around open and close so stops only trigger when price genuinely moves.
    """
    start = datetime(2025, 1, 6, 0, 0, tzinfo=UTC)
    times = pd.DatetimeIndex(
        [start + timedelta(hours=4 * i) for i in range(len(closes))],
        name="time",
    )
    bid_close = np.array(closes, dtype=np.float64)
    bid_open = np.empty_like(bid_close)
    bid_open[0] = bid_close[0]
    bid_open[1:] = bid_close[:-1]
    bid_high = np.maximum(bid_open, bid_close) + 0.0002
    bid_low = np.minimum(bid_open, bid_close) - 0.0002
    return pd.DataFrame(
        {
            "bid_open": bid_open,
            "bid_high": bid_high,
            "bid_low": bid_low,
            "bid_close": bid_close,
            "ask_open": bid_open + spread,
            "ask_high": bid_high + spread,
            "ask_low": bid_low + spread,
            "ask_close": bid_close + spread,
            "volume": np.full(len(closes), 100.0, dtype=np.float64),
        },
        index=times,
    )


def _two_trade_bars() -> pd.DataFrame:
    """Synthetic H4 series producing two clear BUY signals:
    - First signal (around bar 7): price drops sharply after entry -> LOSING trade (stop hit).
    - Second signal (around bar 21): price rises steadily after entry -> WINNING trade.
    """
    closes = [
        # Warm-up & slight downtrend (bars 0..5)
        1.1050,
        1.1040,
        1.1030,
        1.1020,
        1.1010,
        1.1000,
        # First bullish MA cross up (bars 6..7)
        1.1025,
        1.1040,
        # Sharp drop after entry -> hits 30-pip stop (bars 8..11)
        1.0990,
        1.0970,
        1.0960,
        1.0950,
        # Stay low so fast < slow (bars 12..17)
        1.0940,
        1.0935,
        1.0930,
        1.0925,
        1.0920,
        1.0920,
        # Second bullish MA cross up (bars 18..20)
        1.0940,
        1.0960,
        1.0980,
        # Steady rally after entry -> exits profitably at time_stop (bars 21..26)
        1.1010,
        1.1040,
        1.1070,
        1.1100,
        1.1110,
        1.1120,
    ]
    return _bars_from_closes(closes)


def _neutral_context(signal: Signal, seen_bars: pd.DataFrame) -> AssessmentContext:
    del seen_bars
    return AssessmentContext(now=signal.time)


def test_baseline_matches_unmodified_strategy() -> None:
    spec = _make_spec()
    bars = _two_trade_bars()
    cfg = backtest_config(POLICY)

    unmodified = backtest_bars(spec, bars, "EURUSD", BLOCKS, cfg, policy=POLICY)
    assert unmodified.result.metrics.trades >= 2

    report = run_counter_case_ablation(
        spec,
        bars,
        _neutral_context,
        AssessmentConfig(),
        POLICY,
        checks=("trend_against",),
    )

    assert isinstance(report, AblationReport)
    assert report.strategy == spec.name
    assert report.symbol == "EURUSD"
    assert len(report.entries) == 1
    entry = report.entries[0]
    assert isinstance(entry, AblationEntry)
    assert entry.baseline_trades == unmodified.result.metrics.trades
    assert entry.baseline_return_pct == pytest.approx(unmodified.result.metrics.return_pct)
    assert entry.baseline_max_drawdown_pct == pytest.approx(
        unmodified.result.metrics.max_drawdown_pct
    )
    assert entry.baseline_profit_factor == unmodified.result.metrics.profit_factor


def test_check_filtering_losing_trades_improves_and_is_recommended() -> None:
    spec = _make_spec()
    bars = _two_trade_bars()
    midpoint_time = bars.index[14].to_pydatetime()

    def ctx_builder(signal: Signal, seen_bars: pd.DataFrame) -> AssessmentContext:
        del seen_bars
        # Opposing HTF trend on the first (losing) trade, aligned on the second (winning) trade.
        htf = -signal.side.sign if signal.time < midpoint_time else signal.side.sign
        return AssessmentContext(now=signal.time, htf_trend_direction=htf)

    base_config = AssessmentConfig(
        counter_case=CounterCaseConfig(
            trend_against=TrendAgainstConfig(enabled=False, veto=True),
        )
    )

    report = run_counter_case_ablation(
        spec,
        bars,
        ctx_builder,
        base_config,
        POLICY,
        checks=("trend_against",),
    )

    entry = report.entries[0]
    assert entry.check_name == "trend_against"
    assert entry.signals_skipped >= 1
    assert entry.with_check_trades < entry.baseline_trades
    assert entry.with_check_return_pct > entry.baseline_return_pct
    assert entry.with_check_max_drawdown_pct <= entry.baseline_max_drawdown_pct
    assert entry.improves is True
    assert report.recommended_checks == ("trend_against",)


def test_check_filtering_winning_trades_does_not_improve() -> None:
    spec = _make_spec()
    bars = _two_trade_bars()
    midpoint_time = bars.index[14].to_pydatetime()

    def ctx_builder(signal: Signal, seen_bars: pd.DataFrame) -> AssessmentContext:
        del seen_bars
        # Opposing HTF trend on the second (winning) trade, aligned on the first (losing) trade.
        htf = -signal.side.sign if signal.time >= midpoint_time else signal.side.sign
        return AssessmentContext(now=signal.time, htf_trend_direction=htf)

    base_config = AssessmentConfig(
        counter_case=CounterCaseConfig(
            trend_against=TrendAgainstConfig(enabled=False, veto=True),
        )
    )

    report = run_counter_case_ablation(
        spec,
        bars,
        ctx_builder,
        base_config,
        POLICY,
        checks=("trend_against",),
    )

    entry = report.entries[0]
    assert entry.signals_skipped >= 1
    assert entry.with_check_return_pct < entry.baseline_return_pct
    assert entry.improves is False
    assert report.recommended_checks == ()


def test_check_reducing_size_on_losing_trade_counts_reduction_and_improves() -> None:
    spec = _make_spec()
    bars = _two_trade_bars()
    midpoint_time = bars.index[14].to_pydatetime()

    def ctx_builder(signal: Signal, seen_bars: pd.DataFrame) -> AssessmentContext:
        del seen_bars
        # Overextended on the first (losing) trade only -> soft penalty halves size.
        ma_dist = 0.0050 if signal.time < midpoint_time else 0.0005
        return AssessmentContext(now=signal.time, atr=0.0010, ma_distance=ma_dist)

    base_config = AssessmentConfig(
        counter_case=CounterCaseConfig(
            overextended=OverextendedConfig(
                enabled=False, veto=False, penalty=0.25, max_atr_multiple=2.5
            ),
        )
    )

    report = run_counter_case_ablation(
        spec,
        bars,
        ctx_builder,
        base_config,
        POLICY,
        checks=("overextended",),
    )

    entry = report.entries[0]
    assert entry.signals_reduced >= 1
    assert entry.signals_skipped == 0
    assert entry.with_check_trades == entry.baseline_trades
    assert entry.with_check_return_pct > entry.baseline_return_pct
    assert entry.improves is True
    assert report.recommended_checks == ("overextended",)


def test_check_that_never_triggers_does_not_improve() -> None:
    spec = _make_spec()
    bars = _two_trade_bars()

    report = run_counter_case_ablation(
        spec,
        bars,
        _neutral_context,
        AssessmentConfig(),
        POLICY,
        checks=("trend_against", "overextended"),
    )

    assert len(report.entries) == 2
    for entry in report.entries:
        assert entry.signals_reduced == 0
        assert entry.signals_skipped == 0
        assert entry.improves is False
    assert report.recommended_checks == ()


def test_strict_no_lookahead_context_builder_sees_only_up_to_signal_bar() -> None:
    spec = _make_spec()
    bars = _two_trade_bars()
    observed_last_times: list[tuple[datetime, datetime, int]] = []

    def inspecting_builder(signal: Signal, seen_bars: pd.DataFrame) -> AssessmentContext:
        last_open = seen_bars.index[-1].to_pydatetime()
        last_close = last_open + Timeframe.H4.duration
        observed_last_times.append((signal.time, last_close, len(seen_bars)))
        # Must be a prefix of bars ending exactly at the signal bar (no future bars).
        assert last_close == signal.time
        assert len(seen_bars) <= len(bars)
        pd.testing.assert_frame_equal(seen_bars, bars.iloc[: len(seen_bars)])
        return AssessmentContext(now=signal.time)

    run_counter_case_ablation(
        spec,
        bars,
        inspecting_builder,
        AssessmentConfig(),
        POLICY,
        checks=("trend_against",),
    )

    assert observed_last_times, "context_builder must have been called for at least one signal"


def test_unknown_check_name_raises_value_error() -> None:
    spec = _make_spec()
    bars = _two_trade_bars()

    with pytest.raises(ValueError, match="unknown counter-case check"):
        run_counter_case_ablation(
            spec,
            bars,
            _neutral_context,
            AssessmentConfig(),
            POLICY,
            checks=("not_a_real_check",),
        )


def test_high_full_threshold_does_not_overcount_baseline_reductions_or_skips() -> None:
    spec = _make_spec()
    bars = _two_trade_bars()

    def opposing_ctx(signal: Signal, seen_bars: pd.DataFrame) -> AssessmentContext:
        del seen_bars
        return AssessmentContext(now=signal.time, htf_trend_direction=-signal.side.sign)

    # Case 1: baseline already skips every signal (bull_score=0 < half_threshold=0.2).
    already_skipped_cfg = AssessmentConfig(
        full_threshold=0.8,
        half_threshold=0.2,
        counter_case=CounterCaseConfig(
            trend_against=TrendAgainstConfig(enabled=False, veto=False, penalty=0.25),
        ),
    )
    report_skipped = run_counter_case_ablation(
        spec,
        bars,
        opposing_ctx,
        already_skipped_cfg,
        POLICY,
        checks=("trend_against",),
    )
    entry_skipped = report_skipped.entries[0]
    assert entry_skipped.signals_skipped == 0
    assert entry_skipped.signals_reduced == 0
    assert entry_skipped.improves is False

    # Case 2: baseline already halves every signal (0.0 in [-0.5, 0.8)); penalty 0.25 keeps it
    # at 0.5 (-0.25 in [-0.5, 0.8)), so the check did not further reduce or skip any signal.
    already_halved_cfg = AssessmentConfig(
        full_threshold=0.8,
        half_threshold=-0.5,
        counter_case=CounterCaseConfig(
            trend_against=TrendAgainstConfig(enabled=False, veto=False, penalty=0.25),
        ),
    )
    report_halved = run_counter_case_ablation(
        spec,
        bars,
        opposing_ctx,
        already_halved_cfg,
        POLICY,
        checks=("trend_against",),
    )
    entry_halved = report_halved.entries[0]
    assert entry_halved.signals_reduced == 0
    assert entry_halved.signals_skipped == 0
    assert entry_halved.improves is False


def test_format_ablation_markdown_renders_clean_table() -> None:
    report = AblationReport(
        strategy="ablation_test_ma",
        symbol="EURUSD",
        entries=(
            AblationEntry(
                check_name="trend_against",
                baseline_return_pct=-1.20,
                with_check_return_pct=2.45,
                baseline_profit_factor=0.65,
                with_check_profit_factor=None,
                baseline_max_drawdown_pct=2.10,
                with_check_max_drawdown_pct=0.00,
                baseline_trades=2,
                with_check_trades=1,
                signals_reduced=0,
                signals_skipped=1,
                improves=True,
                reason="return -1.20% -> +2.45%, max DD 2.10% -> 0.00%",
            ),
            AblationEntry(
                check_name="overextended",
                baseline_return_pct=-1.20,
                with_check_return_pct=-1.20,
                baseline_profit_factor=0.65,
                with_check_profit_factor=0.65,
                baseline_max_drawdown_pct=2.10,
                with_check_max_drawdown_pct=2.10,
                baseline_trades=2,
                with_check_trades=2,
                signals_reduced=0,
                signals_skipped=0,
                improves=False,
                reason="no signals reduced or skipped",
            ),
        ),
        recommended_checks=("trend_against",),
    )

    md = format_ablation_markdown(report)
    assert "ablation_test_ma" in md
    assert "EURUSD" in md
    assert "| Check |" in md
    assert "| trend_against |" in md
    assert "| overextended |" in md
    assert "Recommended checks" in md
    assert "trend_against" in md
