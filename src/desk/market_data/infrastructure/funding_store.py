"""Parquet-backed storage for perpetual futures funding rates.

Stores one Parquet file per symbol at `{root}/funding/{symbol}.parquet`.
Funding rates are stored as strings so exact `Decimal` precision is preserved
across round-trips (never converted through float64).
"""

import os
import re
from collections.abc import Sequence
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Final

import pandas as pd

from desk.market_data.domain.funding import FundingRate
from desk.market_data.infrastructure.parquet_store import DEFAULT_DATA_ROOT

_ENGINE: Final = "pyarrow"
_SAFE_SYMBOL_RE: Final = re.compile(r"^[A-Za-z0-9_-]+$")


def _validate_symbol(symbol: str) -> str:
    if not _SAFE_SYMBOL_RE.fullmatch(symbol):
        raise ValueError(f"unsafe funding store symbol {symbol!r}: must match ^[A-Za-z0-9_-]+$")
    return symbol


def _require_utc(dt: datetime, name: str) -> datetime:
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise ValueError(f"{name} must be a timezone-aware UTC datetime, got naive {dt!r}")
    return dt.astimezone(UTC)


def _read_parquet(path: Path) -> pd.DataFrame:
    with path.open("rb") as f:
        return pd.read_parquet(f, engine=_ENGINE)


def _write_parquet_atomic(path: Path, df: pd.DataFrame) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".parquet.tmp")
    df.to_parquet(tmp, engine=_ENGINE)
    os.replace(tmp, path)


class ParquetFundingStore:
    """Stores funding rates per symbol at `{root}/funding/{symbol}.parquet`."""

    def __init__(self, root: Path = DEFAULT_DATA_ROOT) -> None:
        self.root = root

    def _path(self, symbol: str) -> Path:
        safe = _validate_symbol(symbol)
        return self.root / "funding" / f"{safe}.parquet"

    def write(self, symbol: str, rates: Sequence[FundingRate]) -> None:
        """Idempotently merge funding rates by `funding_time` (newer write wins)."""
        path = self._path(symbol)
        if not rates:
            return
        for item in rates:
            if item.symbol != symbol:
                raise ValueError(
                    f"funding rate symbol {item.symbol!r} does not match target symbol {symbol!r}"
                )

        new_df = pd.DataFrame(
            {
                "symbol": [item.symbol for item in rates],
                "rate": [str(item.rate) for item in rates],
            },
            index=pd.DatetimeIndex(
                [item.funding_time.astimezone(UTC) for item in rates], name="funding_time"
            ).as_unit("us"),
        )

        merged = pd.concat([_read_parquet(path), new_df]) if path.exists() else new_df
        merged = merged[~merged.index.duplicated(keep="last")].sort_index()
        _write_parquet_atomic(path, merged)

    def read(
        self,
        symbol: str,
        start: datetime | None = None,
        end: datetime | None = None,
    ) -> tuple[FundingRate, ...]:
        """Return stored funding rates with `funding_time` in `[start, end)` sorted ascending."""
        start_utc = _require_utc(start, "start") if start is not None else None
        end_utc = _require_utc(end, "end") if end is not None else None

        path = self._path(symbol)
        if not path.exists():
            return ()

        df = _read_parquet(path)
        if df.empty:
            return ()

        if start_utc is not None:
            df = df[df.index >= pd.Timestamp(start_utc)]
        if end_utc is not None:
            df = df[df.index < pd.Timestamp(end_utc)]
        if df.empty:
            return ()

        df = df.sort_index()
        times = pd.DatetimeIndex(df.index)
        symbols = df["symbol"].tolist()
        rate_strs = df["rate"].tolist()
        return tuple(
            FundingRate(
                symbol=str(sym),
                funding_time=ts.to_pydatetime(),
                rate=Decimal(str(rate_str)),
            )
            for ts, sym, rate_str in zip(times, symbols, rate_strs, strict=True)
        )
