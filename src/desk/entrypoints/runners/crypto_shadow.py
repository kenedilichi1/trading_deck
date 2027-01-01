"""Derive, score and cache the shadow ledger for the dashboard.

Read-only analytics: nothing here places an order, proposes a trade or touches `desk.db`. The
ledger is derived on every read from the crypto journal and the bars, so a restart or a repeated
read can never double-count a signal. Resolved scores are cached in
`runtime/crypto_shadow_cache.jsonl` only to save work; the cache key carries every input of the
score, so a stale entry can never be served. Bars come from the stored Parquet bars and, when
those do not reach far enough, from Gate's public klines (cached for a few minutes)."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Final

import pandas as pd

from desk.entrypoints.runners.crypto_ledger import CryptoLedgerService
from desk.market_data.domain.bar import Timeframe
from desk.market_data.domain.bars import empty_bars
from desk.market_data.domain.instrument import CRYPTO_INSTRUMENTS
from desk.market_data.infrastructure.gateio_public import (
    GateCategory,
    GateMarketDataError,
    GatePublicMarketData,
)
from desk.market_data.infrastructure.parquet_store import ParquetBarStore
from desk.operations.application.shadow_ledger import (
    StrategyShadowInfo,
    score_shadow_signals,
    shadow_signals_from_journal,
)
from desk.operations.domain.shadow_ledger import ScoredShadow, ShadowOutcome
from desk.operations.infrastructure.crypto_journal import JsonlCryptoDecisionJournal
from desk.risk.domain.crypto_policy import CryptoRiskPolicy
from desk.shared.infrastructure.yaml_file import load_yaml

_GATE_BARS_TTL: Final = timedelta(minutes=5)
_FALLBACK_MIN_RR: Final = Decimal("1.5")


class JsonlShadowCache:
    """Append-only cache of resolved outcomes. A bad line is ignored; a key is written once."""

    def __init__(self, path: Path) -> None:
        self._path = path
        self._items: dict[str, ShadowOutcome] = {}
        if path.is_file():
            for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
                try:
                    key, _, body = line.partition("\t")
                    if key and body:
                        self._items[key] = ShadowOutcome.model_validate_json(body)
                except ValueError:
                    continue

    def get(self, key: str) -> ShadowOutcome | None:
        return self._items.get(key)

    def put(self, key: str, outcome: ShadowOutcome) -> None:
        if key in self._items:
            return
        self._items[key] = outcome
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            with self._path.open("a", encoding="utf-8") as fh:
                fh.write(f"{key}\t{outcome.model_dump_json()}\n")
        except OSError:
            pass  # a cache that cannot be written only costs a recompute


@dataclass(frozen=True)
class _GateBars:
    fetched_at: datetime
    frame: pd.DataFrame


class CryptoShadowService:
    def __init__(
        self,
        *,
        crypto_journal_path: Path,
        runtime_dir: Path,
        strategies_root: Path,
        data_root: Path,
        clock: Callable[[], datetime],
        gateio_factory: Callable[[], GatePublicMarketData],
        ledger: CryptoLedgerService,
    ) -> None:
        self._journal = JsonlCryptoDecisionJournal(crypto_journal_path)
        self._cache_path = runtime_dir / "crypto_shadow_cache.jsonl"
        self._spec_dir = strategies_root / "crypto"
        self._store = ParquetBarStore(data_root)
        self._clock = clock
        self._gateio_factory = gateio_factory
        self._ledger = ledger
        self._gate_bars: dict[tuple[str, Timeframe], _GateBars] = {}

    def strategies(self, warnings: list[str]) -> dict[str, StrategyShadowInfo]:
        """Each crypto strategy's bar size and `time_stop` bars, from its spec file."""
        found: dict[str, StrategyShadowInfo] = {}
        if not self._spec_dir.is_dir():
            return found
        for path in sorted(self._spec_dir.glob("*.yaml")):
            try:
                raw = load_yaml(path)
                if not isinstance(raw, dict) or not isinstance(raw.get("name"), str):
                    continue
                exits = raw.get("exits")
                time_stop: int | None = None
                if isinstance(exits, list):
                    for ex in exits:
                        params = ex.get("params") if isinstance(ex, dict) else None
                        if (
                            isinstance(ex, dict)
                            and ex.get("block") == "time_stop"
                            and isinstance(params, dict)
                            and isinstance(params.get("bars"), int)
                            and params["bars"] >= 1
                        ):
                            time_stop = params["bars"]
                found[raw["name"]] = StrategyShadowInfo(
                    timeframe=Timeframe(str(raw.get("timeframe"))), time_stop_bars=time_stop
                )
            except (ValueError, OSError) as exc:
                warnings.append(f"{path.name}: could not read its timeframe and time stop ({exc}).")
        return found

    def scored(self, policy: CryptoRiskPolicy | None, warnings: list[str]) -> list[ScoredShadow]:
        signals = shadow_signals_from_journal(self._journal.read_all(), warnings)
        rules = self._ledger.rules(policy)
        frames: dict[tuple[str, Timeframe], pd.DataFrame] = {}
        infos = self.strategies(warnings)

        earliest: dict[tuple[str, Timeframe], datetime] = {}
        for s in signals:
            info = infos.get(s.strategy)
            if info is not None:
                key = (s.symbol, info.timeframe)
                earliest[key] = min(earliest.get(key, s.bar_time), s.bar_time)

        def bars_for(symbol: str, tf: Timeframe, since: datetime) -> pd.DataFrame:
            key = (symbol, tf)
            if key not in frames:
                frames[key] = self._bars(symbol, tf, earliest.get(key, since), warnings)
            return frames[key]

        def fee_rate(symbol: str) -> Decimal:
            return self._ledger.fee_rate(symbol, policy, warnings)

        return score_shadow_signals(
            signals,
            strategies=infos,
            bars_for=bars_for,
            fee_rate_for=fee_rate,
            min_reward_risk=rules.min_reward_risk if policy is not None else _FALLBACK_MIN_RR,
            cache=JsonlShadowCache(self._cache_path),
            warnings=warnings,
        )

    def _bars(
        self, symbol: str, tf: Timeframe, since: datetime, warnings: list[str]
    ) -> pd.DataFrame:
        """Stored bars from `since`, topped up from Gate's public klines when the stored ones
        stop well short of now. Stored bars win where both have a bar."""
        stored = self._store.read(symbol, tf, start=since)
        now = self._clock()
        newest = pd.DatetimeIndex(stored.index).max() if not stored.empty else None
        if newest is not None and newest.to_pydatetime() >= now - tf.duration * 2:
            return stored
        fetched = self._gate_klines(symbol, tf, since, now, warnings)
        if fetched.empty:
            return stored
        merged = pd.concat([stored, fetched])
        return merged[~merged.index.duplicated(keep="first")].sort_index()

    def _gate_klines(
        self, symbol: str, tf: Timeframe, since: datetime, now: datetime, warnings: list[str]
    ) -> pd.DataFrame:
        cached = self._gate_bars.get((symbol, tf))
        if cached is not None and now - cached.fetched_at < _GATE_BARS_TTL:
            return cached.frame
        inst = CRYPTO_INSTRUMENTS.get(symbol)
        category: GateCategory = (
            "spot" if inst is not None and inst.market_kind == "crypto_spot" else "linear"
        )
        try:
            frame = self._gateio_factory().fetch_klines_range(
                symbol, tf, start=since, end=now, category=category, max_pages=10
            )
        except (GateMarketDataError, OSError, ValueError) as exc:
            warnings.append(
                f"{symbol} {tf}: stored bars stop short and Gate.io klines are unavailable "
                f"({exc}); signals that need them stay pending."
            )
            frame = empty_bars()
        self._gate_bars[(symbol, tf)] = _GateBars(now, frame)
        return frame
