"""Funding rate and open interest positioning flags (pure domain, strictly causal)."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal

from desk.market_data.domain.funding import FundingRate
from desk.strategies.domain.structure.series import PriceSeries


@dataclass(frozen=True)
class FundingSnapshot:
    """Pure-domain funding-rate observation (UTC time + decimal rate)."""

    time: datetime
    rate: Decimal


@dataclass(frozen=True)
class OpenInterestSnapshot:
    """Pure-domain open-interest observation (UTC time + open interest)."""

    time: datetime
    open_interest: Decimal
    open_interest_usd: Decimal | None = None


FundingInput = FundingRate | FundingSnapshot


@dataclass(frozen=True)
class PositioningSummary:
    """Crowding and leveraged-squeeze flags derived from funding and open interest."""

    latest_funding_rate: Decimal | None
    funding_time: datetime | None
    oi_change_pct: float | None
    price_change_pct: float | None
    crowded_longs: bool
    crowded_shorts: bool
    leveraged_squeeze_risk: bool
    reasons: tuple[str, ...]


def empty_positioning_summary() -> PositioningSummary:
    return PositioningSummary(
        latest_funding_rate=None,
        funding_time=None,
        oi_change_pct=None,
        price_change_pct=None,
        crowded_longs=False,
        crowded_shorts=False,
        leveraged_squeeze_risk=False,
        reasons=(),
    )


def _funding_time(item: FundingInput) -> datetime:
    t = item.funding_time if isinstance(item, FundingRate) else item.time
    return t.astimezone(UTC)


def analyze_positioning(
    series: PriceSeries,
    *,
    funding: Sequence[FundingInput] | None = None,
    open_interest: Sequence[OpenInterestSnapshot] | None = None,
    as_of_time: datetime | None = None,
    lookback_bars: int = 24,
    crowded_long_funding_rate: Decimal = Decimal("0.0005"),
    crowded_short_funding_rate: Decimal = Decimal("-0.0005"),
    squeeze_oi_change_pct: float = 5.0,
    squeeze_price_change_pct: float = 2.0,
) -> PositioningSummary:
    """Compute causal funding/OI crowding flags using observations at or before `as_of_time`."""
    n = len(series)
    if n == 0:
        return empty_positioning_summary()

    cutoff = as_of_time.astimezone(UTC) if as_of_time is not None else series.times[-1]

    # Latest causal funding rate
    latest_funding_rate: Decimal | None = None
    latest_funding_time: datetime | None = None
    if funding:
        eligible_funding = [item for item in funding if _funding_time(item) <= cutoff]
        if eligible_funding:
            latest = max(eligible_funding, key=_funding_time)
            latest_funding_rate = latest.rate
            latest_funding_time = _funding_time(latest)

    # Price change % over lookback_bars
    price_change_pct: float | None = None
    lookback_start_time: datetime | None = None
    if lookback_bars >= 1 and n > lookback_bars:
        start_idx = n - 1 - lookback_bars
        base_price = float(series.close[start_idx])
        curr_price = float(series.close[-1])
        if base_price > 0.0:
            price_change_pct = (curr_price - base_price) / base_price * 100.0
        lookback_start_time = series.times[start_idx]

    # OI change % over the same causal lookback window
    oi_change_pct: float | None = None
    if open_interest and lookback_start_time is not None:
        eligible_oi = sorted(
            (pt for pt in open_interest if pt.time.astimezone(UTC) <= cutoff),
            key=lambda pt: pt.time.astimezone(UTC),
        )
        if len(eligible_oi) >= 2:
            latest_oi = eligible_oi[-1]
            # Pick the latest OI observation at or before lookback_start_time;
            # fall back to earliest observation within the window if none predates it.
            baseline_candidates = [
                pt for pt in eligible_oi if pt.time.astimezone(UTC) <= lookback_start_time
            ]
            baseline_oi = baseline_candidates[-1] if baseline_candidates else eligible_oi[0]
            if baseline_oi.open_interest > 0 and baseline_oi is not latest_oi:
                oi_change_pct = float(
                    (latest_oi.open_interest - baseline_oi.open_interest)
                    / baseline_oi.open_interest
                    * Decimal(100)
                )

    crowded_longs = (
        latest_funding_rate is not None and latest_funding_rate >= crowded_long_funding_rate
    )
    crowded_shorts = (
        latest_funding_rate is not None and latest_funding_rate <= crowded_short_funding_rate
    )
    leveraged_squeeze_risk = (
        crowded_longs
        and oi_change_pct is not None
        and price_change_pct is not None
        and oi_change_pct >= squeeze_oi_change_pct
        and price_change_pct >= squeeze_price_change_pct
    )

    reasons: list[str] = []
    if crowded_longs and latest_funding_rate is not None:
        reasons.append(
            f"crowded_longs: funding {latest_funding_rate:.6f} >= {crowded_long_funding_rate:.6f}"
        )
    if crowded_shorts and latest_funding_rate is not None:
        reasons.append(
            f"crowded_shorts: funding {latest_funding_rate:.6f} <= {crowded_short_funding_rate:.6f}"
        )
    if leveraged_squeeze_risk and oi_change_pct is not None and price_change_pct is not None:
        reasons.append(
            "leveraged_squeeze_risk: "
            f"price +{price_change_pct:.2f}% & OI +{oi_change_pct:.2f}% with high funding"
        )

    return PositioningSummary(
        latest_funding_rate=latest_funding_rate,
        funding_time=latest_funding_time,
        oi_change_pct=oi_change_pct,
        price_change_pct=price_change_pct,
        crowded_longs=crowded_longs,
        crowded_shorts=crowded_shorts,
        leveraged_squeeze_risk=leveraged_squeeze_risk,
        reasons=tuple(reasons),
    )
