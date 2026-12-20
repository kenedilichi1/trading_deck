"""The replay use case that `desk replay` and the dashboard's replay job share."""

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from desk.entrypoints.runners.progress import Cancelled, RunFailed
from desk.entrypoints.runners.replay import ReplayRunner
from desk.market_data.infrastructure.parquet_store import ParquetBarStore
from desk.risk.domain.policy import RiskPolicy
from desk.risk.infrastructure.policy_file import RiskPolicyError
from desk.shared.infrastructure.paths import REPO_ROOT
from desk.strategies.domain.blocks.registry import BLOCKS
from tests.entrypoints.runners.recording import RecordingReporter
from tests.operations.replay_fixtures import ingested_store, m1_history
from tests.risk.risk_fixtures import policy

LONDON = REPO_ROOT / "strategies" / "baselines" / "london_breakout.yaml"
START, END = date(2024, 1, 8), date(2024, 1, 19)


@pytest.fixture(scope="module")
def store(tmp_path_factory: pytest.TempPathFactory) -> ParquetBarStore:
    return ingested_store(tmp_path_factory.mktemp("bars"), m1_history(8, seed=1))


def runner(store: ParquetBarStore, replays: Path, *, broken: bool = False) -> ReplayRunner:
    def loader() -> RiskPolicy:
        if broken:
            raise RiskPolicyError("config/risk.yaml: nope")
        return policy()

    return ReplayRunner(
        registry_factory=lambda: BLOCKS,
        store_factory=lambda: store,
        replays_dir=replays,
        policy_loader=loader,
    )


def test_a_replay_returns_its_summary_and_files(store: ParquetBarStore, tmp_path: Path) -> None:
    reporter = RecordingReporter()
    outcome = runner(store, tmp_path).run(LONDON, START, END, account_id="r1", reporter=reporter)
    assert outcome.account_id == "r1" and outcome.db == tmp_path / "r1.db" and outcome.db.is_file()
    assert outcome.flag == tmp_path / "r1.KILL"
    assert outcome.summary.strategy == "london_breakout" and outcome.summary.bars > 0
    assert reporter.fractions[-1] == 1.0


def test_the_default_account_id_names_the_strategy_and_pair(
    store: ParquetBarStore, tmp_path: Path
) -> None:
    outcome = runner(store, tmp_path).run(LONDON, START, END)
    assert outcome.account_id == "replay-london_breakout-EURUSD"


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"account_id": "../evil"}, "plain name"),
        ({"balance": Decimal(0)}, "balance"),
        ({"pair": "XXXYYY"}, "XXXYYY"),
    ],
)
def test_bad_parameters_are_refused_before_anything_runs(
    store: ParquetBarStore, tmp_path: Path, changes: dict[str, object], message: str
) -> None:
    with pytest.raises(RunFailed, match=message):
        runner(store, tmp_path).run(LONDON, START, END, **changes)  # type: ignore[arg-type]
    assert not list(tmp_path.glob("*"))


def test_without_a_valid_policy_it_refuses(store: ParquetBarStore, tmp_path: Path) -> None:
    with pytest.raises(RunFailed, match="risk policy"):
        runner(store, tmp_path, broken=True).run(LONDON, START, END)


def test_a_cancelled_replay_leaves_no_run_behind(store: ParquetBarStore, tmp_path: Path) -> None:
    with pytest.raises(Cancelled):
        runner(store, tmp_path).run(
            LONDON, START, END, account_id="c1", reporter=RecordingReporter(cancel_at_check=2)
        )
    assert list(tmp_path.glob("c1*")) == []
