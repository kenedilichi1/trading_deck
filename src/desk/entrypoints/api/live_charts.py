"""GET /api/charts/live: live & historical trendbars from cTrader Open API.

Supports all 8 timeframes (M1, M5, M15, H1, H4, D1, W1, MN1) and cursor pagination
via `before=<iso>` so the user can scroll/walk back to older history on demand.
Credentials are loaded from environment variables or `.env` and never returned.
"""

import os
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Query

from desk.market_data.domain.instrument import INSTRUMENTS
from desk.risk.domain.policy import RiskPolicy
from desk.shared.domain.record import Record
from desk.trading.infrastructure.ctrader.config import (
    CTraderConfigError,
    load_ctrader_config,
)
from desk.trading.infrastructure.ctrader.market_feed import (
    LiveTimeframe,
    MarketFeedError,
    TrendBar,
    fetch_trendbars,
)


class LiveBarPoint(Record):
    time: str
    open: str
    high: str
    low: str
    close: str
    volume: int


class LiveChartResponse(Record):
    symbol: str
    timeframe: LiveTimeframe
    precision: int
    source: str
    bars: tuple[LiveBarPoint, ...]
    oldest_time: str | None
    newest_time: str | None
    available_pairs: tuple[str, ...]
    warnings: tuple[str, ...]


def _read_dotenv(path: Path) -> dict[str, str]:
    merged = dict(os.environ)
    if not path.is_file():
        return merged
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, value = stripped.split("=", 1)
        k = key.strip()
        v = value.strip().strip('"').strip("'")
        if k and not merged.get(k):
            merged[k] = v
    return merged


def _parse_before(raw: str | None) -> datetime | None:
    if not raw or not raw.strip():
        return None
    dt = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _format_bar(bar: TrendBar, precision: int) -> LiveBarPoint:
    ts = bar.time.astimezone(UTC).isoformat().replace("+00:00", "Z")
    return LiveBarPoint(
        time=ts,
        open=f"{bar.open:.{precision}f}",
        high=f"{bar.high:.{precision}f}",
        low=f"{bar.low:.{precision}f}",
        close=f"{bar.close:.{precision}f}",
        volume=bar.volume,
    )


def live_charts_router(
    policy_loader: Callable[[], RiskPolicy],
    env_path: Path,
) -> APIRouter:
    router = APIRouter()

    @router.get("/api/charts/live")
    def get_live_chart(
        symbol: Annotated[str, Query()] = "EURUSD",
        timeframe: Annotated[LiveTimeframe, Query()] = "M15",
        count: Annotated[int, Query(ge=10, le=1000)] = 300,
        before: Annotated[str | None, Query()] = None,
    ) -> LiveChartResponse:
        sym = symbol.strip().upper()
        instrument = INSTRUMENTS.get(sym)
        precision = instrument.digits if instrument is not None else 5
        pairs = tuple(sorted(INSTRUMENTS))

        if instrument is None:
            return LiveChartResponse(
                symbol=sym,
                timeframe=timeframe,
                precision=precision,
                source="ctrader",
                bars=(),
                oldest_time=None,
                newest_time=None,
                available_pairs=pairs,
                warnings=(f"Unknown pair {sym}. Pick a known pair from the dropdown.",),
            )

        try:
            policy = policy_loader()
            env = _read_dotenv(env_path)
            cfg = load_ctrader_config(env, account_mode=policy.account_mode)
        except (CTraderConfigError, Exception) as e:
            return LiveChartResponse(
                symbol=sym,
                timeframe=timeframe,
                precision=precision,
                source="ctrader",
                bars=(),
                oldest_time=None,
                newest_time=None,
                available_pairs=pairs,
                warnings=(f"cTrader not ready: {e}",),
            )

        try:
            to_time = _parse_before(before)
        except ValueError:
            return LiveChartResponse(
                symbol=sym,
                timeframe=timeframe,
                precision=precision,
                source="ctrader",
                bars=(),
                oldest_time=None,
                newest_time=None,
                available_pairs=pairs,
                warnings=(f"Invalid `before` timestamp: {before!r}",),
            )

        try:
            raw_bars = fetch_trendbars(
                config=cfg,
                symbol=sym,
                timeframe=timeframe,
                to_time=to_time,
                count=count,
                precision=precision,
            )
        except MarketFeedError as e:
            return LiveChartResponse(
                symbol=sym,
                timeframe=timeframe,
                precision=precision,
                source="ctrader",
                bars=(),
                oldest_time=None,
                newest_time=None,
                available_pairs=pairs,
                warnings=(f"Could not fetch live cTrader bars: {e}",),
            )

        points = tuple(_format_bar(b, precision) for b in raw_bars)
        return LiveChartResponse(
            symbol=sym,
            timeframe=timeframe,
            precision=precision,
            source=f"ctrader_{cfg.account_mode}",
            bars=points,
            oldest_time=points[0].time if points else None,
            newest_time=points[-1].time if points else None,
            available_pairs=pairs,
            warnings=(),
        )

    return router
