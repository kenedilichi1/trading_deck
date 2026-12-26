import argparse
import sqlite3
from collections.abc import Callable
from pathlib import Path

import pytest

from desk.entrypoints import cli
from desk.entrypoints.cli.replay import register
from desk.market_data.infrastructure.parquet_store import ParquetBarStore
from desk.risk.domain.policy import RiskPolicy
from desk.risk.infrastructure.policy_file import RiskPolicyError
from desk.shared.infrastructure.database import DEFAULT_DB_PATH
from desk.shared.infrastructure.paths import REPO_ROOT
from desk.strategies.domain.blocks.registry import BLOCKS
from tests.operations.replay_fixtures import ingested_store, m1_history
from tests.risk.risk_fixtures import policy

BASELINES = REPO_ROOT / "strategies" / "baselines"
RANGE = ("--start", "2024-01-08", "--end", "2024-01-19")


@pytest.fixture(scope="module")
def store(tmp_path_factory: pytest.TempPathFactory) -> ParquetBarStore:
    return ingested_store(tmp_path_factory.mktemp("bars"), m1_history(8, seed=1))


class Desk:
    def __init__(
        self,
        replays: Path,
        store: ParquetBarStore,
        policy_loader: Callable[[], RiskPolicy] = lambda: policy(),
    ) -> None:
        self.replays = replays
        parser = argparse.ArgumentParser(prog="desk")
        register(
            parser.add_subparsers(required=True),
            registry_factory=lambda: BLOCKS,
            store_factory=lambda: store,
            replays_dir=replays,
            policy_loader=policy_loader,
        )
        self.parser = parser

    def __call__(self, *argv: str) -> int:
        args = self.parser.parse_args(list(argv))
        code: int = args.handler(args)
        return code

    def db(self, account_id: str) -> sqlite3.Connection:
        return sqlite3.connect(self.replays / f"{account_id}.db")


@pytest.fixture
def desk(tmp_path: Path, store: ParquetBarStore) -> Desk:
    return Desk(tmp_path / "replays", store)


LONDON = str(BASELINES / "london_breakout.yaml")


def test_replay_runs_a_spec_through_the_pipeline_and_prints_a_summary(
    desk: Desk, capsys: pytest.CaptureFixture[str]
) -> None:
    assert desk("replay", LONDON, *RANGE, "--account-id", "t1") == 0
    out = capsys.readouterr().out
    assert "london_breakout EURUSD" in out
    assert "trades" in out and "net P&L" in out and "decisions" in out
    db = desk.db("t1")
    decisions = db.execute("SELECT COUNT(*) FROM decisions").fetchone()[0]
    assert decisions > 0
    assert db.execute("SELECT COUNT(*) FROM fills").fetchone()[0] >= decisions  # opens at least
    assert f"{desk.replays / 't1.db'}" in out


def test_the_default_account_id_names_the_strategy_and_pair(desk: Desk) -> None:
    assert desk("replay", LONDON, *RANGE) == 0
    assert (desk.replays / "replay-london_breakout-EURUSD.db").exists()


def test_a_replay_starts_fresh_each_time(desk: Desk) -> None:
    assert desk("replay", LONDON, *RANGE, "--account-id", "t2") == 0
    first = desk.db("t2").execute("SELECT COUNT(*) FROM decisions").fetchone()[0]
    assert desk("replay", LONDON, *RANGE, "--account-id", "t2") == 0
    assert desk.db("t2").execute("SELECT COUNT(*) FROM decisions").fetchone()[0] == first


def test_replay_has_its_own_kill_switch_and_leaves_the_desks_alone(
    desk: Desk, tmp_path: Path
) -> None:
    real_flag = REPO_ROOT / "runtime" / "KILL"
    real_db = DEFAULT_DB_PATH
    before = {p: fingerprint(p) for p in (real_flag, real_db)}
    stale = desk.replays / "t3.KILL"
    stale.parent.mkdir(parents=True)
    stale.write_text("an engaged replay switch from an earlier run")
    assert desk("replay", LONDON, *RANGE, "--account-id", "t3") == 0
    assert not stale.exists()  # a replay starts with its own switch off
    # The desk's own flag and database: same existence, same modification time, same bytes.
    assert {p: fingerprint(p) for p in before} == before


def fingerprint(path: Path) -> tuple[int, bytes] | None:
    """None if absent; else the modification time (ns) and the contents."""
    if not path.exists():
        return None
    return path.stat().st_mtime_ns, path.read_bytes()


def test_a_replay_that_hits_the_drawdown_limit_engages_its_own_switch_file(
    tmp_path: Path, store: ParquetBarStore
) -> None:
    tight = policy(loss_limits={"daily_pct": "0.1", "weekly_pct": "0.2", "max_drawdown_pct": "0.3"})
    desk = Desk(tmp_path / "replays", store, lambda: tight)
    assert desk("replay", LONDON, *RANGE, "--account-id", "t4") == 0
    kinds = [r[0] for r in desk.db("t4").execute("SELECT kind FROM events")]
    assert "kill_switch_engaged" in kinds and "loss_limit_hit" in kinds
    assert (desk.replays / "t4.KILL").exists()


def test_replay_refuses_without_a_valid_risk_policy(
    tmp_path: Path, store: ParquetBarStore, capsys: pytest.CaptureFixture[str]
) -> None:
    def broken() -> RiskPolicy:
        raise RiskPolicyError("config/risk.yaml: missing")

    desk = Desk(tmp_path / "replays", store, broken)
    assert desk("replay", LONDON, *RANGE) == 1
    assert "risk policy" in capsys.readouterr().err
    assert not (tmp_path / "replays").exists()


def test_replay_refuses_a_spec_that_needs_data_the_desk_lacks(
    desk: Desk, capsys: pytest.CaptureFixture[str]
) -> None:
    assert desk("replay", str(BASELINES / "daily_trend_carry.yaml"), *RANGE) == 1
    assert "not available yet" in capsys.readouterr().err


@pytest.mark.parametrize("bad", ["../desk", "a/b", "", ".hidden", "x y"])
def test_replay_refuses_an_account_id_that_is_not_a_plain_name(
    desk: Desk, capsys: pytest.CaptureFixture[str], bad: str
) -> None:
    assert desk("replay", LONDON, *RANGE, "--account-id", bad) == 1
    assert "account id" in capsys.readouterr().err
    assert not desk.replays.exists()


def test_replay_with_no_bars_in_the_range_says_so(
    desk: Desk, capsys: pytest.CaptureFixture[str]
) -> None:
    code = desk("replay", LONDON, "--start", "2030-01-01", "--end", "2030-01-05")
    assert code == 1
    assert "no EURUSD" in capsys.readouterr().err


def test_replay_is_wired_into_the_desk_command() -> None:
    with pytest.raises(SystemExit) as exit_info:
        cli.main(["replay", "--help"])
    assert exit_info.value.code == 0
