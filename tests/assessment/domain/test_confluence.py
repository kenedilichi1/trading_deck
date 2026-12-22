from datetime import UTC, datetime
from decimal import Decimal

from desk.assessment.domain.config import ConfluenceWeights
from desk.assessment.domain.confluence import score_confluence
from desk.assessment.domain.context import AssessmentContext
from desk.intelligence.domain.macro import IntelligenceSnapshot
from desk.intelligence.domain.shock import ShockAssessment
from desk.shared.domain.primitives import Side
from desk.strategies.domain.signal import Signal

T0 = datetime(2026, 6, 15, 14, 0, tzinfo=UTC)


def _signal(side: Side = Side.BUY, symbol: str = "EURUSD") -> Signal:
    ref = Decimal("1.10000")
    stop = Decimal("1.09500") if side is Side.BUY else Decimal("1.10500")
    return Signal(
        id="sig-1",
        strategy="ema_cross",
        strategy_version=1,
        symbol=symbol,
        timeframe="H1",
        side=side,
        time=T0,
        reference_price=ref,
        stop_price=stop,
    )


def _snapshot(
    *,
    rate_score: float = 0.0,
    news_score: float = 0.0,
    calendar_score: float = 0.0,
    positioning_score: float = 0.0,
) -> IntelligenceSnapshot:
    none_eur = ShockAssessment(currency="EUR", level="none", evaluated_at=T0)
    none_usd = ShockAssessment(currency="USD", level="none", evaluated_at=T0)
    return IntelligenceSnapshot(
        symbol="EURUSD",
        as_of=T0,
        base_shock=none_eur,
        quote_shock=none_usd,
        base_blackout=False,
        quote_blackout=False,
        rate_diff_pct=1.0,
        rate_score=rate_score,
        calendar_score=calendar_score,
        news_score=news_score,
        positioning_score=positioning_score,
        risk_mood_score=0.0,
        headline_count=2,
    )


def test_confluence_scores_agreeing_sources_for_buy_and_sell() -> None:
    weights = ConfluenceWeights()
    snap = _snapshot(rate_score=0.8, news_score=0.6, calendar_score=-0.5, positioning_score=0.4)
    ctx = AssessmentContext(now=T0, snapshot=snap, htf_trend_direction=1)

    buy_score, buy_reasons = score_confluence(_signal(Side.BUY), ctx, weights)
    buy_sources = {r.source for r in buy_reasons}
    assert buy_sources == {
        "confluence.rate_diff",
        "confluence.news_bias",
        "confluence.positioning",
        "confluence.htf_trend",
    }
    assert 0.0 < buy_score <= 1.0

    # For SELL, only calendar_score (-0.5) agrees
    sell_score, sell_reasons = score_confluence(_signal(Side.SELL), ctx, weights)
    assert [r.source for r in sell_reasons] == ["confluence.calendar"]
    assert 0.0 < sell_score < buy_score


def test_confluence_full_agreement_caps_at_one_and_missing_data_is_zero() -> None:
    weights = ConfluenceWeights()
    snap = _snapshot(rate_score=1.0, news_score=1.0, calendar_score=1.0, positioning_score=1.0)
    ctx_full = AssessmentContext(now=T0, snapshot=snap, htf_trend_direction=1)
    score, reasons = score_confluence(_signal(Side.BUY), ctx_full, weights)
    assert score == 1.0
    assert len(reasons) == 5

    ctx_empty = AssessmentContext(now=T0)
    zero_score, empty_reasons = score_confluence(_signal(Side.BUY), ctx_empty, weights)
    assert zero_score == 0.0
    assert empty_reasons == ()
