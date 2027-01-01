"""Record research runs as trials (research.domain.trial) without ever breaking the run."""

import logging
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime

import pandas as pd

from desk.research.application.backtest import BacktestRun
from desk.research.application.ports import TrialStore
from desk.research.domain.metrics import TRADING_DAYS_PER_YEAR, daily_returns
from desk.research.domain.trial import ParamValue, TrialKind, make_trial
from desk.strategies.domain.spec import StrategySpec, spec_hash

_LOG = logging.getLogger(__name__)


class TrialRecorder:
    def __init__(self, store: TrialStore, clock: Callable[[], datetime]) -> None:
        self._store = store
        self._clock = clock

    def backtest(self, run: BacktestRun, kind: TrialKind = "backtest") -> bool:
        """Record a forex backtest: returns per FX trade date from its equity curve. True
        when it was a new trial."""
        return self.curve(
            run.spec,
            run.pair,
            kind=kind,
            returns=daily_returns(run.result.equity),
            periods_per_year=float(TRADING_DAYS_PER_YEAR),
            data_hash=run.data_hash,
            start=run.first_bar,
            end=run.last_bar,
            settings={"risk_pct": run.config.risk_pct},
        )

    def curve(
        self,
        spec: StrategySpec,
        symbol: str,
        *,
        kind: TrialKind,
        returns: pd.Series | Sequence[float] | None = None,
        periods_per_year: float | None = None,
        data_hash: str | None = None,
        start: datetime | None = None,
        end: datetime | None = None,
        params: Mapping[str, ParamValue] | None = None,
        settings: Mapping[str, ParamValue] | None = None,
    ) -> bool:
        """Record one run of `spec` on `symbol`."""
        return self.named(
            spec.name,
            spec_hash(spec),
            symbol,
            str(spec.timeframe),
            kind=kind,
            returns=returns,
            periods_per_year=periods_per_year,
            data_hash=data_hash,
            start=start,
            end=end,
            params=params,
            settings=settings,
        )

    def named(
        self,
        strategy: str,
        content_hash: str,
        symbol: str,
        timeframe: str,
        *,
        kind: TrialKind,
        returns: pd.Series | Sequence[float] | None = None,
        periods_per_year: float | None = None,
        data_hash: str | None = None,
        start: datetime | None = None,
        end: datetime | None = None,
        params: Mapping[str, ParamValue] | None = None,
        settings: Mapping[str, ParamValue] | None = None,
    ) -> bool:
        """Record a run of something that has no spec file (funding capture). A store that
        fails is logged, not raised: the registry is evidence, and losing a line must not
        lose the run."""
        try:
            trial = make_trial(
                strategy=strategy,
                spec_hash=content_hash,
                symbol=symbol,
                timeframe=timeframe,
                kind=kind,
                recorded_at=self._clock(),
                data_hash=data_hash,
                start=start,
                end=end,
                params=params,
                settings=settings,
                returns=returns,
                periods_per_year=periods_per_year,
            )
            return self._store.record(trial)
        except OSError as e:
            _LOG.warning("could not record a %s trial of %s: %s", kind, strategy, e)
            return False
