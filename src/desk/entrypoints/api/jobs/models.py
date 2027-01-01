"""What a job is asked to do, how it is told apart, and what it leaves behind."""

import re
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Final, Literal

from pydantic import BaseModel, Field, JsonValue, model_validator

from desk.entrypoints.api.spec_views import ConsistencyCheckView, SpecFileView
from desk.market_data.domain.instrument import CRYPTO_INSTRUMENTS, INSTRUMENTS
from desk.market_data.infrastructure.csv_source import CsvFormat
from desk.research.domain.crypto_ablation import (
    AblationItem,
    RandomEntryBenchmarkResult,
)
from desk.research.domain.crypto_validation import (
    CryptoStressScenarioResult,
    CryptoWalkForwardResult,
)
from desk.research.domain.result import Metrics

CryptoSymbol = Literal[
    "BTCUSDT",
    "ETHUSDT",
    "SOLUSDT",
    "BTCUSDT_SPOT",
    "ETHUSDT_SPOT",
    "SOLUSDT_SPOT",
]
CryptoExecutionMode = Literal["dry_run", "testnet", "spot_paper"]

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
    "crypto_backtest",
    "crypto_funding_capture",
    "crypto_run_step",
    "crypto_validate",
]
FailureKind = Literal["network", "error"]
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
    include_spot: bool = False

    @model_validator(mode="after")
    def _valid(self) -> "CryptoFetchParams":
        if self.symbol not in CRYPTO_INSTRUMENTS:
            raise ValueError(f"unknown crypto symbol {self.symbol!r}")
        return self


class CryptoFetchJob(BaseModel):
    kind: Literal["crypto_fetch"]
    params: CryptoFetchParams


class CryptoBacktestParams(BaseModel):
    spec: str
    symbol: str
    start_equity: float = Field(default=10_000.0, gt=0, allow_inf_nan=False)
    risk_pct: float = Field(default=0.5, gt=0, le=1.0, allow_inf_nan=False)
    max_leverage: float = Field(default=1.0, gt=0, le=2.0, allow_inf_nan=False)

    @model_validator(mode="after")
    def _valid(self) -> "CryptoBacktestParams":
        if self.symbol not in CRYPTO_INSTRUMENTS:
            raise ValueError(f"unknown crypto symbol {self.symbol!r}")
        return self


class CryptoBacktestJob(BaseModel):
    kind: Literal["crypto_backtest"]
    params: CryptoBacktestParams


class CryptoFundingCaptureParams(BaseModel):
    perp_symbol: Literal["BTCUSDT", "ETHUSDT", "SOLUSDT"] = "BTCUSDT"
    timeframe: Literal["H1", "H4"] = "H4"
    start_equity: float = Field(default=10_000.0, gt=0, allow_inf_nan=False)
    allocation_pct: float = Field(default=80.0, gt=0, le=100.0, allow_inf_nan=False)
    entry_annualized_pct: float = Field(default=15.0, ge=0, allow_inf_nan=False)
    exit_annualized_pct: float = Field(default=0.0, allow_inf_nan=False)

    @model_validator(mode="after")
    def _valid(self) -> "CryptoFundingCaptureParams":
        if self.exit_annualized_pct >= self.entry_annualized_pct:
            raise ValueError("exit_annualized_pct must be strictly less than entry_annualized_pct")
        return self


class CryptoFundingCaptureJob(BaseModel):
    kind: Literal["crypto_funding_capture"]
    params: CryptoFundingCaptureParams


class CryptoRunStepParams(BaseModel):
    spec: str = Field(min_length=1)
    symbol: CryptoSymbol = "BTCUSDT"
    execution_mode: CryptoExecutionMode = "dry_run"
    bars_source: Literal["live", "stored"] = "live"

    @model_validator(mode="after")
    def _valid(self) -> "CryptoRunStepParams":
        is_spot = self.symbol.endswith("_SPOT")
        if self.execution_mode == "testnet" and is_spot:
            raise ValueError(
                "Gate.io testnet execution is futures-only; "
                "use spot_paper or dry_run for *_SPOT symbols."
            )
        if self.execution_mode == "spot_paper" and not is_spot:
            raise ValueError("Spot paper execution is for *_SPOT symbols only.")
        return self


class CryptoRunStepJob(BaseModel):
    kind: Literal["crypto_run_step"]
    params: CryptoRunStepParams


class CryptoValidateParams(BaseModel):
    spec: str = Field(min_length=1)
    symbol: CryptoSymbol = "BTCUSDT"
    start_equity: float = Field(default=10_000.0, gt=0, allow_inf_nan=False)
    risk_pct: float = Field(default=0.5, gt=0, le=1.0, allow_inf_nan=False)
    max_leverage: float = Field(default=1.0, gt=0, le=2.0, allow_inf_nan=False)
    n_folds: int = Field(default=3, ge=2, le=6)


class CryptoValidateJob(BaseModel):
    kind: Literal["crypto_validate"]
    params: CryptoValidateParams


JobRequest = Annotated[
    DataFetchJob
    | DataImportJob
    | RebuildBarsJob
    | StrategyValidateJob
    | BacktestJob
    | ReplayJob
    | IntelligenceRefreshJob
    | CryptoFetchJob
    | CryptoBacktestJob
    | CryptoFundingCaptureJob
    | CryptoRunStepJob
    | CryptoValidateJob,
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


class CryptoBacktestJobResult(BaseModel):
    kind: Literal["crypto_backtest"] = "crypto_backtest"
    strategy: str
    symbol: str
    timeframe: str
    bars_count: int
    funding_count: int
    trades: int
    net_pnl: float
    return_pct: float
    cagr_pct: float
    max_drawdown_pct: float
    sharpe: float
    calmar: float | None
    win_rate_pct: float
    total_fees: float
    total_funding_pnl: float
    benchmark_return_pct: float
    benchmark_sharpe: float
    benchmark_max_drawdown_pct: float
    beats_benchmark: bool


class CryptoFundingCaptureJobResult(BaseModel):
    kind: Literal["crypto_funding_capture"] = "crypto_funding_capture"
    perp_symbol: str
    spot_symbol: str
    timeframe: str
    trades: int
    net_pnl: float
    return_pct: float
    cagr_pct: float
    max_drawdown_pct: float
    sharpe: float
    calmar: float | None
    total_fees: float
    total_funding_pnl: float
    benchmark_return_pct: float
    benchmark_sharpe: float
    benchmark_max_drawdown_pct: float
    beats_benchmark: bool


class CryptoRunStepResult(BaseModel):
    kind: Literal["crypto_run_step"] = "crypto_run_step"
    strategy: str
    symbol: str
    timeframe: str
    execution_mode: CryptoExecutionMode
    bars_source: Literal["live", "stored"]
    bars_evaluated: int
    last_closed_bar_time: datetime | None
    equity_usdt: str
    halted: bool
    halt_reason: str | None
    warming_up: bool = False
    position_action: Literal[
        "none",
        "hold",
        "closed",
        "dry_run_close",
        "stop_tightened",
        "dry_run_stop_tightened",
    ] = "none"
    signal_found: bool
    signal_side: Literal["buy", "sell"] | None = None
    outcome: Literal["filled", "dry_run", "rejected", "emergency_closed"] | None = None
    qty: str = "0"
    entry_price: str | None = None
    stop_loss: str | None = None
    client_order_id: str | None = None
    reasons: list[str] = Field(default_factory=list)
    kill_switch_triggered: bool = False
    # True when engaging the kill switch failed (the flag could not be written): the switch is
    # NOT engaged, so the autopilot halts at once and the owner is alerted.
    kill_engage_failed: bool = False


class CryptoValidateJobResult(BaseModel):
    kind: Literal["crypto_validate"] = "crypto_validate"
    strategy: str
    symbol: str
    timeframe: str
    bars_count: int
    funding_count: int
    walk_forward: CryptoWalkForwardResult
    stress_scenarios: list[CryptoStressScenarioResult]
    random_entry: RandomEntryBenchmarkResult
    ablation: list[AblationItem]
    promotion_gate_passed: bool
    gate_reasons: list[str]
    # Look-ahead and warm-up checks of the strategy on these stored bars. A failing look-ahead
    # check means the strategy uses future data; the promotion gate above is not changed by it.
    consistency: list[ConsistencyCheckView] = []
    consistency_on: str | None = None


JobResult = Annotated[
    DataFetchResult
    | DataImportResult
    | RebuildBarsResult
    | StrategyValidateResult
    | BacktestResult
    | ReplayResult
    | IntelligenceRefreshResult
    | CryptoFetchResult
    | CryptoBacktestJobResult
    | CryptoFundingCaptureJobResult
    | CryptoRunStepResult
    | CryptoValidateJobResult,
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
        | CryptoBacktestJobResult
        | CryptoFundingCaptureJobResult
        | CryptoRunStepResult
        | CryptoValidateJobResult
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
    # Why a failed job failed, as a typed signal so callers need not read the error text:
    # "network" (the exchange or data source could not be reached) or "error" (anything else).
    # None for a job that did not fail, and for jobs saved before this field existed.
    failure_kind: FailureKind | None = None
    cancel_requested: bool = False
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None
