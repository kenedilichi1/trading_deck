from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from desk.entrypoints import cli
from desk.entrypoints.cli import main
from desk.market_data.application.ingest import ingest
from desk.market_data.infrastructure.parquet_store import ParquetBarStore
from desk.risk.infrastructure.policy_file import RISK_POLICY_PATH
from desk.shared.infrastructure.paths import REPO_ROOT
from tests.bar_fixtures import random_walk_bars


def test_check_reports_demo_mode(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["check"]) == 0
    out = capsys.readouterr().out
    assert "account mode:   DEMO" in out
    assert "EURUSD" in out


@pytest.mark.parametrize("text", ["account_mode: live\n", "account_mode: [demo\n"])
def test_check_fails_closed_on_bad_policy(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], text: str
) -> None:
    bad = tmp_path / "risk.yaml"
    bad.write_text(text)
    assert main(["check", "--risk-config", str(bad)]) == 1
    assert "no trading allowed" in capsys.readouterr().err


def test_check_shows_engaged_kill_switch(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    flag = tmp_path / "KILL"
    flag.touch()
    policy = tmp_path / "risk.yaml"
    policy.write_text(
        RISK_POLICY_PATH.read_text().replace("flag_file: runtime/KILL", f"flag_file: {flag}")
    )
    assert main(["check", "--risk-config", str(policy)]) == 0
    assert "kill switch:    ENGAGED" in capsys.readouterr().out


def test_init_db_migrates(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = tmp_path / "desk.db"
    assert main(["init-db", "--db", str(db)]) == 0
    assert db.exists()
    assert "schema version 1" in capsys.readouterr().out


def test_data_commands_are_wired(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code = main(["data", "status", "--symbol", "EURUSD", "--root", str(tmp_path)])
    assert code in (0, 1)  # an empty store may report "nothing stored"
    assert "EURUSD" in capsys.readouterr().out


def test_strategy_validate_checks_the_real_baselines(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["strategy", "validate", str(REPO_ROOT / "strategies" / "baselines")]) == 0
    out = capsys.readouterr().out
    for name in ("turtle_breakout", "ema_crossover", "london_breakout", "bollinger_reversion"):
        assert name in out
    assert "rate_differential" in out  # daily_trend_carry waits for rate data


class _RandomWalkSource:
    """A MinuteBarSource serving a synthetic random walk, one UTC day at a time."""

    name = "random walk"

    def minute_bars(self, symbol: str, day: date) -> pd.DataFrame:
        return random_walk_bars(
            1440, seed=day.toordinal(), start=f"{day} 00:00", freq="1min", volatility=0.00015
        )


@pytest.fixture
def desk_with_history(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    data_root = tmp_path / "data"
    store = ParquetBarStore(data_root)
    report = ingest(_RandomWalkSource(), store, "EURUSD", date(2024, 1, 1), date(2024, 4, 30))
    assert not report.failed
    monkeypatch.setattr(cli, "DATA_ROOT", data_root)
    monkeypatch.setattr(cli, "REPORTS_DIR", tmp_path / "reports")
    return tmp_path


def test_backtest_runs_end_to_end_and_writes_a_report(
    desk_with_history: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    spec = REPO_ROOT / "strategies" / "baselines" / "ema_crossover.yaml"
    assert main(["backtest", str(spec)]) == 0
    assert "ema_crossover" in capsys.readouterr().out
    reports = list((desk_with_history / "reports").glob("ema_crossover-EURUSD-*"))
    assert {p.suffix for p in reports} == {".md", ".json"}


def test_backtest_baselines_runs_all_and_skips_carry(
    desk_with_history: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["backtest", "--baselines"]) == 0
    out = capsys.readouterr().out
    for name in ("turtle_breakout", "ema_crossover", "london_breakout", "bollinger_reversion"):
        assert name in out
    assert "daily_trend_carry" in out and "rate_differential" in out
