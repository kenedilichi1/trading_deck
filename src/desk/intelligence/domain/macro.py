"""Pure point-in-time macro scorers and IntelligenceSnapshot bundle."""

import math
from collections.abc import Sequence
from datetime import UTC, date, datetime

from pydantic import Field

from desk.intelligence.domain.calendar import (
    CalendarEvent,
    ImpactLevel,
    calendar_surprise_score,
    is_in_blackout,
)
from desk.intelligence.domain.news import NewsItem
from desk.intelligence.domain.shock import ShockAssessment, ShockConfig, detect_shock
from desk.shared.domain.record import Record
from desk.shared.domain.time import UtcDatetime

# Pro-cyclical (+) vs safe-haven (-) risk sensitivity weights by currency.
_RISK_SENSITIVITY: dict[str, float] = {
    "AUD": 1.0,
    "NZD": 1.0,
    "CAD": 0.7,
    "GBP": 0.3,
    "EUR": 0.3,
    "USD": -0.5,
    "CHF": -1.0,
    "JPY": -1.0,
}


class RateObservation(Record):
    """Central-bank policy or short-term benchmark interest rate observation."""

    currency: str
    observed_at: UtcDatetime
    rate_pct: float = Field(allow_inf_nan=False)
    source: str


class CotObservation(Record):
    """CFTC Commitments of Traders positioning report, gated by published_at (no lookahead)."""

    currency: str
    report_date: date
    published_at: UtcDatetime
    net_noncommercial: int
    open_interest: int = Field(ge=0)
    source: str


class RiskMoodObservation(Record):
    """Cross-market risk-on / risk-off proxy observation (e.g. VIX)."""

    observed_at: UtcDatetime
    proxy_name: str
    value: float = Field(allow_inf_nan=False)
    source: str


class IntelligenceSnapshot(Record):
    """Immutable point-in-time intelligence bundle for one FX pair."""

    symbol: str
    as_of: UtcDatetime
    base_shock: ShockAssessment
    quote_shock: ShockAssessment
    base_blackout: bool
    quote_blackout: bool
    rate_diff_pct: float | None = Field(default=None, allow_inf_nan=False)
    rate_score: float = Field(ge=-1.0, le=1.0, allow_inf_nan=False)
    calendar_score: float = Field(ge=-1.0, le=1.0, allow_inf_nan=False)
    news_score: float = Field(ge=-1.0, le=1.0, allow_inf_nan=False)
    positioning_score: float = Field(ge=-1.0, le=1.0, allow_inf_nan=False)
    risk_mood_score: float = Field(ge=-1.0, le=1.0, allow_inf_nan=False)
    headline_count: int = Field(ge=0)


def _require_utc(dt: datetime, name: str) -> datetime:
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")
    return dt.astimezone(UTC)


def _clamp(value: float) -> float:
    return max(-1.0, min(1.0, value))


def rate_differential(
    rates: Sequence[RateObservation],
    base: str,
    quote: str,
    at: datetime,
) -> float | None:
    """Latest (base_rate - quote_rate) using only observations with observed_at <= at."""
    at_utc = _require_utc(at, "at")
    base_ccy = base.strip().upper()
    quote_ccy = quote.strip().upper()

    base_obs: RateObservation | None = None
    quote_obs: RateObservation | None = None

    for obs in rates:
        if obs.observed_at > at_utc:
            continue
        ccy = obs.currency.strip().upper()
        if ccy == base_ccy and (
            base_obs is None
            or (obs.observed_at, obs.source) >= (base_obs.observed_at, base_obs.source)
        ):
            base_obs = obs
        elif ccy == quote_ccy and (
            quote_obs is None
            or (obs.observed_at, obs.source) >= (quote_obs.observed_at, quote_obs.source)
        ):
            quote_obs = obs

    if base_obs is None or quote_obs is None:
        return None
    return base_obs.rate_pct - quote_obs.rate_pct


def score_rate_differential(diff_pct: float | None, *, scale_pct: float = 3.0) -> float:
    """Map rate differential (percentage points) into [-1.0, 1.0]."""
    if diff_pct is None:
        return 0.0
    if scale_pct <= 0:
        raise ValueError("scale_pct must be positive")
    return _clamp(math.tanh(diff_pct / scale_pct))


def score_positioning(
    cot: Sequence[CotObservation],
    base: str,
    quote: str,
    at: datetime,
) -> float:
    """CFTC net non-commercial % of open interest (base - quote) using published_at <= at."""
    at_utc = _require_utc(at, "at")
    base_ccy = base.strip().upper()
    quote_ccy = quote.strip().upper()

    base_obs: CotObservation | None = None
    quote_obs: CotObservation | None = None

    for obs in cot:
        if obs.published_at > at_utc:
            continue
        ccy = obs.currency.strip().upper()
        key = (obs.published_at, obs.report_date, obs.source)
        if ccy == base_ccy and (
            base_obs is None
            or key >= (base_obs.published_at, base_obs.report_date, base_obs.source)
        ):
            base_obs = obs
        elif ccy == quote_ccy and (
            quote_obs is None
            or key >= (quote_obs.published_at, quote_obs.report_date, quote_obs.source)
        ):
            quote_obs = obs

    if base_obs is None and quote_obs is None:
        return 0.0

    def _ratio(obs: CotObservation | None) -> float:
        if obs is None or obs.open_interest <= 0:
            return 0.0
        return _clamp(obs.net_noncommercial / obs.open_interest)

    return _clamp(_ratio(base_obs) - _ratio(quote_obs))


def _proxy_mood(proxy_name: str, value: float) -> float | None:
    name = proxy_name.strip().upper()
    if name == "VIX":
        # VIX ~20 is neutral; higher VIX = risk-off (negative), lower = risk-on (positive).
        return math.tanh((20.0 - value) / 10.0)
    if name in ("RISK_ON", "SPX_RET", "EQUITY_TREND"):
        return math.tanh(value)
    return None


def score_risk_mood(
    observations: Sequence[RiskMoodObservation],
    base: str,
    quote: str,
    at: datetime,
) -> float:
    """Pair risk-on/risk-off bias in [-1.0, 1.0] from proxies with observed_at <= at."""
    at_utc = _require_utc(at, "at")
    base_ccy = base.strip().upper()
    quote_ccy = quote.strip().upper()

    latest_by_proxy: dict[str, RiskMoodObservation] = {}
    for obs in observations:
        if obs.observed_at > at_utc:
            continue
        proxy_key = obs.proxy_name.strip().upper()
        prev = latest_by_proxy.get(proxy_key)
        if prev is None or (obs.observed_at, obs.source) >= (prev.observed_at, prev.source):
            latest_by_proxy[proxy_key] = obs

    mood_scores: list[float] = []
    for proxy_key, obs in sorted(latest_by_proxy.items()):
        mapped = _proxy_mood(proxy_key, obs.value)
        if mapped is not None:
            mood_scores.append(mapped)

    if not mood_scores:
        return 0.0

    global_mood = sum(mood_scores) / len(mood_scores)
    pair_sensitivity = _RISK_SENSITIVITY.get(base_ccy, 0.0) - _RISK_SENSITIVITY.get(quote_ccy, 0.0)
    return _clamp(global_mood * (pair_sensitivity / 2.0))


def score_news_bias(
    news: Sequence[NewsItem],
    base: str,
    quote: str,
    at: datetime,
    *,
    half_life_hours: float = 24.0,
) -> float:
    """Exponentially decayed hawkish/dovish news tone bias (base - quote), published_at <= at."""
    if half_life_hours <= 0:
        raise ValueError("half_life_hours must be positive")

    at_utc = _require_utc(at, "at")
    base_ccy = base.strip().upper()
    quote_ccy = quote.strip().upper()

    base_num = 0.0
    base_den = 0.0
    quote_num = 0.0
    quote_den = 0.0

    for item in news:
        if item.published_at > at_utc:
            continue
        age_hours = (at_utc - item.published_at).total_seconds() / 3600.0
        weight = 0.5 ** (age_hours / half_life_hours)
        ccys = {c.upper() for c in item.currencies}
        if base_ccy in ccys:
            base_num += item.tone_score * weight
            base_den += weight
        if quote_ccy in ccys:
            quote_num += item.tone_score * weight
            quote_den += weight

    base_tone = base_num / base_den if base_den > 0.0 else 0.0
    quote_tone = quote_num / quote_den if quote_den > 0.0 else 0.0
    return _clamp(base_tone - quote_tone)


class SnapshotSettings(Record):
    """How a snapshot reads its inputs: the blackout window, the shock thresholds and how far
    back news and calendar surprises still count. The defaults are the desk's standard."""

    blackout_min_impact: ImpactLevel = "high"
    blackout_minutes_before: int = 30
    blackout_minutes_after: int = 15
    shock_config: ShockConfig | None = None
    atr_move_multiple: float | None = None
    spread_multiple: float | None = None
    news_half_life_hours: float = 24.0
    calendar_lookback_hours: float = 24.0


DEFAULT_SNAPSHOT_SETTINGS = SnapshotSettings()


def build_snapshot(
    symbol: str,
    as_of: datetime,
    *,
    base: str | None = None,
    quote: str | None = None,
    news: Sequence[NewsItem] = (),
    calendar: Sequence[CalendarEvent] = (),
    rates: Sequence[RateObservation] = (),
    cot: Sequence[CotObservation] = (),
    risk_mood: Sequence[RiskMoodObservation] = (),
    settings: SnapshotSettings = DEFAULT_SNAPSHOT_SETTINGS,
) -> IntelligenceSnapshot:
    """Build a deterministic point-in-time IntelligenceSnapshot for symbol at as_of."""
    as_of_utc = _require_utc(as_of, "as_of")
    clean_symbol = symbol.strip().upper()

    if base is None or quote is None:
        if len(clean_symbol) != 6:
            raise ValueError(f"cannot infer base/quote from symbol {symbol!r}; pass explicitly")
        base_ccy = (base or clean_symbol[:3]).strip().upper()
        quote_ccy = (quote or clean_symbol[3:]).strip().upper()
    else:
        base_ccy = base.strip().upper()
        quote_ccy = quote.strip().upper()

    base_shock = detect_shock(
        base_ccy,
        as_of_utc,
        news,
        atr_move_multiple=settings.atr_move_multiple,
        spread_multiple=settings.spread_multiple,
        config=settings.shock_config,
    )
    quote_shock = detect_shock(
        quote_ccy,
        as_of_utc,
        news,
        atr_move_multiple=settings.atr_move_multiple,
        spread_multiple=settings.spread_multiple,
        config=settings.shock_config,
    )
    base_blackout = is_in_blackout(
        calendar,
        base_ccy,
        as_of_utc,
        min_impact=settings.blackout_min_impact,
        minutes_before=settings.blackout_minutes_before,
        minutes_after=settings.blackout_minutes_after,
    )
    quote_blackout = is_in_blackout(
        calendar,
        quote_ccy,
        as_of_utc,
        min_impact=settings.blackout_min_impact,
        minutes_before=settings.blackout_minutes_before,
        minutes_after=settings.blackout_minutes_after,
    )

    rate_diff = rate_differential(rates, base_ccy, quote_ccy, as_of_utc)
    r_score = score_rate_differential(rate_diff)

    base_cal = calendar_surprise_score(
        calendar, base_ccy, as_of_utc, lookback_hours=settings.calendar_lookback_hours
    )
    quote_cal = calendar_surprise_score(
        calendar, quote_ccy, as_of_utc, lookback_hours=settings.calendar_lookback_hours
    )
    cal_score = _clamp(base_cal - quote_cal)

    n_score = score_news_bias(
        news, base_ccy, quote_ccy, as_of_utc, half_life_hours=settings.news_half_life_hours
    )
    pos_score = score_positioning(cot, base_ccy, quote_ccy, as_of_utc)
    mood_score = score_risk_mood(risk_mood, base_ccy, quote_ccy, as_of_utc)

    pair_ccys = {base_ccy, quote_ccy}
    headline_count = sum(
        1
        for item in news
        if item.published_at <= as_of_utc and bool(pair_ccys & {c.upper() for c in item.currencies})
    )

    return IntelligenceSnapshot(
        symbol=clean_symbol,
        as_of=as_of_utc,
        base_shock=base_shock,
        quote_shock=quote_shock,
        base_blackout=base_blackout,
        quote_blackout=quote_blackout,
        rate_diff_pct=rate_diff,
        rate_score=r_score,
        calendar_score=cal_score,
        news_score=n_score,
        positioning_score=pos_score,
        risk_mood_score=mood_score,
        headline_count=headline_count,
    )
