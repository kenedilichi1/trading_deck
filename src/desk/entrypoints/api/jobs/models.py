"""What a job is asked to do, how it is told apart, and what it leaves behind."""

import re
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Final, Literal

from pydantic import BaseModel, Field, JsonValue, model_validator

from desk.entrypoints.api.spec_views import SpecFileView
from desk.market_data.domain.instrument import CRYPTO_INSTRUMENTS, INSTRUMENTS
from desk.market_data.infrastructure.csv_source import CsvFormat
from desk.research.domain.result import Metrics

_SAFE_BATCH_ID: Final = re.compile(r"^[A-Za-z0-9_-]{1,64}$")

JobKind = Literal[
    "data_fetch",
    "data_import",
    "rebuild_bars",
    "strategy_validate",
    "backtest",
    "replay",
    "intelligence_refresh",
    "crypto_fetch",
]
JobStatus = Literal["queued", "running", "done", "failed", "cancelled"]


# --- what a job is asked to do -------------------------------------------------------------


class DataFetchParams(BaseModel):
    symbol: str
    start: date
    end: date

    @model_validator(mode="after")
    def _valid(self) -> "DataFetchParams":
        if self.symbol not in INSTRUMENTS:
            raise ValueError(f"unknown symbol {self.symbol!r}")
        if self.end < self.start:
            raise ValueError("end is before start")
        return self


class RebuildBarsParams(BaseModel):
    symbol: str
    start: date | None = None  # default: the first stored day
    end: date | None = None  # default: the last stored day

    @model_validator(mode="after")
    def _valid(self) -> "RebuildBarsParams":
        if self.symbol not in INSTRUMENTS:
            raise ValueError(f"unknown symbol {self.symbol!r}")
        if self.start and self.end and self.end < self.start:
            raise ValueError("end is before start")
        return self


class StrategyValidateParams(BaseModel):
    paths: list[str] = Field(default_factory=list, max_length=100)  # empty: inbox and baselines


class BacktestParams(BaseModel):
    spec: str | None = None  # a path under strategies/
    baselines: bool = False
    pair: str | None = None
    start: date | None = None
    end: date | None = None

    @model_validator(mode="after")
    def _valid(self) -> "BacktestParams":
        if (self.spec is None) == (not self.baselines):
            raise ValueError("give either a spec or baselines: true, not both or neither")
        if self.pair is not None and self.pair not in INSTRUMENTS:
            raise ValueError(f"unknown pair {self.pair!r}")
        if self.start and self.end and self.end < self.start:
            raise ValueError("end is before start")
        return self


class ReplayParams(BaseModel):
    spec: str
    pair: str | None = None
    start: date
    end: date
    balance: Decimal = Field(default=Decimal(10_000), gt=0, allow_inf_nan=False)

    @model_validator(mode="after")
    def _valid(self) -> "ReplayParams":
        if self.pair is not None and self.pair not in INSTRUMENTS:
            raise ValueError(f"unknown pair {self.pair!r}")
        if self.end < self.start:
            raise ValueError("end is before start")
        return self


class DataImportParams(BaseModel):
    symbol: str
    csv_format: CsvFormat = "histdata"
    batch_id: str
    utc_offset_hours: float | None = None
    spread: float | None = Field(default=None, ge=0, allow_inf_nan=False)

    @model_validator(mode="after")
    def _valid(self) -> "DataImportParams":
        if self.symbol not in INSTRUMENTS:
            raise ValueError(f"unknown symbol {self.symbol!r}")
        if not _SAFE_BATCH_ID.match(self.batch_id):
            raise ValueError("invalid batch_id")
        return self


class DataFetchJob(BaseModel):
    kind: Literal["data_fetch"]
    params: DataFetchParams


class DataImportJob(BaseModel):
    kind: Literal["data_import"]
    params: DataImportParams


class RebuildBarsJob(BaseModel):
    kind: Literal["rebuild_bars"]
    params: RebuildBarsParams


class StrategyValidateJob(BaseModel):
    kind: Literal["strategy_validate"]
    params: StrategyValidateParams = StrategyValidateParams()


class BacktestJob(BaseModel):
    kind: Literal["backtest"]
    params: BacktestParams


class ReplayJob(BaseModel):
    kind: Literal["replay"]
    params: ReplayParams


class IntelligenceRefreshParams(BaseModel):
    pass


class IntelligenceRefreshJob(BaseModel):
    kind: Literal["intelligence_refresh"]
    params: IntelligenceRefreshParams = IntelligenceRefreshParams()


class CryptoFetchParams(BaseModel):
    symbol: str
    timeframe: Literal["M15", "H1", "H4", "D1"] = "H4"
    days: int = Field(default=30, ge=1, le=365)

    @model_validator(mode="after")
    def _valid(self) -> "CryptoFetchParams":
        if self.symbol not in CRYPTO_INSTRUMENTS:
            raise ValueError(f"unknown crypto symbol {self.symbol!r}")
        return self


class CryptoFetchJob(BaseModel):
    kind: Literal["crypto_fetch"]
    params: CryptoFetchParams


JobRequest = Annotated[
    DataFetchJob
    | DataImportJob
    | RebuildBarsJob
    | StrategyValidateJob
    | BacktestJob
    | ReplayJob
    | IntelligenceRefreshJob
    | CryptoFetchJob,
    Field(discriminator="kind"),
]


# --- what a job produced -------------------------------------------------------------------


class DayFailureView(BaseModel):
    day: date
    reason: str


class DataFetchResult(BaseModel):
    kind: Literal["data_fetch"]
    symbol: str
    start: date
    end: date
    end_moved: bool
    fetched: list[date]
    empty: list[date]
    failed: list[DayFailureView]
    skipped: int


class DataImportResult(BaseModel):
    kind: Literal["data_import"]
    symbol: str
    start: date
    end: date
    days_imported: int
    assumed_spread: bool
    source: str


class RebuildBarsResult(BaseModel):
    kind: Literal["rebuild_bars"]
    symbol: str
    start: date
    end: date
    days_rebuilt: int


class StrategyValidateResult(BaseModel):
    kind: Literal["strategy_validate"]
    files: list[SpecFileView]
    valid: int
    invalid: int


class BacktestRunView(BaseModel):
    strategy: str
    pair: str
    timeframe: str
    first_bar: datetime
    last_bar: datetime
    bars: int
    metrics: Metrics
    verdict: str | None
    warnings: list[str]
    report_markdown: str  # paths of the report files
    report_json: str


class BacktestResult(BaseModel):
    kind: Literal["backtest"]
    runs: list[BacktestRunView]
    skipped: list[str]
    problems: list[str]


class ReplayResult(BaseModel):
    kind: Literal["replay"]
    run_id: str  # `replay:<account_id>`: open it with ?run=
    account_id: str
    strategy: str
    pair: str
    bars: int
    trades: int
    winners: int
    currency: str
    net_pnl: str
    final_balance: str
    open_positions: int
    decisions: dict[str, int]
    events: dict[str, int]


class IntelligenceRefreshResult(BaseModel):
    kind: Literal["intelligence_refresh"]
    news_saved: int
    rates_saved: int
    cot_saved: int
    errors: list[str]


class CryptoFetchResult(BaseModel):
    kind: Literal["crypto_fetch"] = "crypto_fetch"
    symbol: str
    timeframe: str
    bars_fetched: int
    funding_fetched: int
    start: datetime
    end: datetime


JobResult = Annotated[
    DataFetchResult
    | DataImportResult
    | RebuildBarsResult
    | StrategyValidateResult
    | BacktestResult
    | ReplayResult
    | IntelligenceRefreshResult
    | CryptoFetchResult,
    Field(discriminator="kind"),
]


@dataclass(frozen=True)
class JobOutcome:
    result: (
        DataFetchResult
        | DataImportResult
        | RebuildBarsResult
        | StrategyValidateResult
        | BacktestResult
        | ReplayResult
        | IntelligenceRefreshResult
        | CryptoFetchResult
    )
    failure: str | None  # the job ends `failed` with this reason, but keeps its result


class Job(BaseModel):
    id: str
    kind: JobKind
    params: dict[str, JsonValue]
    status: JobStatus
    progress: float | None = None  # 0 to 1 where it can be measured
    log: list[str] = Field(default_factory=list)  # the last lines
    result: JobResult | None = None
    error: str | None = None
    cancel_requested: bool = False
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None
