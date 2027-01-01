import json
from datetime import date, datetime, timedelta
from pathlib import Path

import numpy as np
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
    assert "schema version 5" in capsys.readouterr().out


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


def test_backtest_records_a_trial_in_the_registry(
    desk_with_history: Path, private_trial_registry: Path
) -> None:
    spec = REPO_ROOT / "strategies" / "baselines" / "ema_crossover.yaml"
    assert main(["backtest", str(spec)]) == 0
    strategies = {
        json.loads(line)["strategy"] for line in private_trial_registry.read_text().splitlines()
    }
    assert "ema_crossover" in strategies


def test_backtest_baselines_runs_all_and_skips_carry(
    desk_with_history: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["backtest", "--baselines"]) == 0
    out = capsys.readouterr().out
    for name in ("turtle_breakout", "ema_crossover", "london_breakout", "bollinger_reversion"):
        assert name in out
    assert "daily_trend_carry" in out and "rate_differential" in out


def _write_histdata(path: Path, days: int) -> None:
    """Bid-only HistData M1 file (EST, UTC-5) with a gentle random walk."""
    rng = np.random.default_rng(3)
    start = datetime(2024, 3, 4, 0, 0)  # noqa: DTZ001 (a Monday, EST wall clock)
    price, lines = 1.1000, []
    for minute in range(days * 1440):
        t = start + timedelta(minutes=minute)
        close = round(price + rng.normal(0, 0.00008), 5)
        high, low = max(price, close) + 0.00003, min(price, close) - 0.00003
        lines.append(f"{t:%Y%m%d %H%M%S};{price:.5f};{high:.5f};{low:.5f};{close:.5f};0")
        price = close
    path.write_text("\n".join(lines) + "\n")


def test_backtest_on_csv_with_assumed_spread_warns_through_the_cli(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    csv, data_root = tmp_path / "eurusd.csv", tmp_path / "data"
    _write_histdata(csv, days=12)
    import_args = ["data", "import-csv", str(csv), "--symbol", "EURUSD", "--format", "histdata"]
    assert main([*import_args, "--root", str(data_root)]) == 0
    monkeypatch.setattr(cli, "DATA_ROOT", data_root)
    monkeypatch.setattr(cli, "REPORTS_DIR", tmp_path / "reports")
    capsys.readouterr()

    spec = REPO_ROOT / "strategies" / "baselines" / "bollinger_reversion.yaml"
    assert main(["backtest", str(spec)]) == 0

    out = capsys.readouterr().out
    assert "costs are assumed" in out and "csv with assumed spread" in out
    report = next((tmp_path / "reports").glob("bollinger_reversion-EURUSD-*.md")).read_text()
    assert "csv with assumed spread" in report
    assert "don't promote" in report


def test_check_says_when_the_leverage_cap_is_not_set(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    policy = tmp_path / "risk.yaml"
    policy.write_text(RISK_POLICY_PATH.read_text().split("\nleverage:")[0])
    assert main(["check", "--risk-config", str(policy)]) == 0
    assert "leverage cap:   NOT SET" in capsys.readouterr().out


def test_kill_command_is_wired(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as raised:
        main(["kill", "--help"])
    assert raised.value.code == 0
    assert "--status" in capsys.readouterr().out
