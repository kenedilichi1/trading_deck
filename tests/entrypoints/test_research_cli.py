import argparse
import json
import shutil
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
import yaml

from desk.entrypoints.research_cli import register
from desk.market_data.domain.bar import Timeframe
from desk.risk.domain.policy import RiskPolicy
from desk.risk.infrastructure.policy_file import RiskPolicyError
from desk.shared.infrastructure.paths import REPO_ROOT
from tests.bar_fixtures import random_walk_bars
from tests.fake_blocks import FAKE_REGISTRY
from tests.research.application.test_backtest import FakeStore, policy
from tests.strategies.domain.test_spec import valid_raw

NOW = datetime(2026, 12, 19, 10, 0, tzinfo=UTC)
FREQ = {Timeframe.M15: "15min", Timeframe.H1: "1h", Timeframe.H4: "4h", Timeframe.D1: "1D"}


def full_store() -> FakeStore:
    return FakeStore(
        {
            (pair, tf): random_walk_bars(600, seed=3, freq=freq)
            for pair in ("EURUSD", "GBPUSD")
            for tf, freq in FREQ.items()
        }
    )


class Desk:
    """A parser with only the research commands, wired to fakes and a temporary tree."""

    def __init__(
        self,
        root: Path,
        store: FakeStore,
        data_source: str | None = None,
        policy_loader: Callable[[], RiskPolicy] = lambda: policy(),
    ) -> None:
        self.root = root
        self.store = store
        self.reports = root / "reports" / "backtests"
        parser = argparse.ArgumentParser(prog="desk")
        commands = parser.add_subparsers(required=True)
        register(
            commands,
            lambda: FAKE_REGISTRY,
            lambda: store,
            strategies_root=root / "strategies",
            reports_dir=self.reports,
            clock=lambda: NOW,
            data_source=data_source,
            policy_loader=policy_loader,
        )
        self.parser = parser

    def __call__(self, *argv: str) -> int:
        args = self.parser.parse_args(list(argv))
        code: int = args.handler(args)
        return code


@pytest.fixture
def desk(tmp_path: Path) -> Desk:
    (tmp_path / "strategies" / "inbox").mkdir(parents=True)
    shutil.copytree(REPO_ROOT / "strategies" / "baselines", tmp_path / "strategies" / "baselines")
    return Desk(tmp_path, full_store())


def write_spec(path: Path, **changes: Any) -> Path:
    raw = valid_raw()
    raw.update(changes)
    path.write_text(yaml.safe_dump(raw, sort_keys=False))
    return path


def inbox(desk: Desk) -> Path:
    return desk.root / "strategies" / "inbox"


# --- strategy validate --------------------------------------------------------------------


def test_validate_defaults_to_inbox_and_baselines(
    desk: Desk, capsys: pytest.CaptureFixture[str]
) -> None:
    write_spec(inbox(desk) / "mine.yaml", name="mine")
    assert desk("strategy", "validate") == 0
    out = capsys.readouterr().out
    assert "OK       " in out
    assert "inbox/mine.yaml" in out
    assert "baselines/ema_crossover.yaml" in out
    assert "baseline to beat: EURUSD H4: ema_crossover" in out
    assert "warning: filters.0: 'carry_filter' needs rate_differential data" in out
    assert "6 files: 6 ok, 0 invalid" in out


def test_validate_fails_on_any_invalid_file(desk: Desk, capsys: pytest.CaptureFixture[str]) -> None:
    good = write_spec(inbox(desk) / "good.yaml", name="good", timeframe="M15")
    bad = write_spec(
        inbox(desk) / "bad.yaml", name="bad", missing_blocks=["volume_spike: tick volume"]
    )
    raw = yaml.safe_load(bad.read_text())
    raw["entry"]["block"] = "moon_phase"
    bad.write_text(yaml.safe_dump(raw))
    broken = inbox(desk) / "broken.yaml"
    broken.write_text("name: x\nname: y\n")
    assert desk("strategy", "validate", str(good), str(bad), str(broken)) == 1
    out = capsys.readouterr().out
    assert "baseline to beat: EURUSD M15: london_breakout" in out
    assert "INVALID  " in out
    assert "error: entry: unknown block 'moon_phase'" in out
    assert "missing blocks: volume_spike: tick volume" in out
    assert "duplicate key 'name'" in out
    assert "3 files: 1 ok, 2 invalid" in out


def test_validate_with_no_files(desk: Desk, capsys: pytest.CaptureFixture[str]) -> None:
    assert desk("strategy", "validate", str(inbox(desk))) == 0
    assert "no spec files found" in capsys.readouterr().out


# --- backtest SPEC --------------------------------------------------------------------------


def test_backtest_prints_metrics_writes_reports_and_compares_with_the_baseline(
    desk: Desk, capsys: pytest.CaptureFixture[str]
) -> None:
    spec = write_spec(inbox(desk) / "mine.yaml", name="mine")
    assert desk("backtest", str(spec)) == 0
    out = capsys.readouterr().out
    assert "mine EURUSD H4" in out
    assert "net P&L" in out
    assert "the best baseline, ema_crossover, on EURUSD H4" in out
    stem = "mine-EURUSD-20261219T100000Z"
    assert sorted(p.name for p in desk.reports.iterdir()) == [f"{stem}.json", f"{stem}.md"]
    assert f"report: {desk.reports / stem}.md" in out


def test_backtest_warns_about_trade_dates_without_bars(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    bars = random_walk_bars(600, seed=3, freq="4h")
    gap = (bars.index >= "2024-01-09 22:00") & (bars.index < "2024-01-11 22:00")
    store = FakeStore({("EURUSD", Timeframe.H4): bars.loc[~gap]})
    desk = Desk(tmp_path, store, data_source="the test store")
    spec = write_spec(tmp_path / "mine.yaml", name="mine")
    assert desk("backtest", str(spec)) == 0
    out = capsys.readouterr().out
    assert (
        "warning: no bars on 2 FX trade dates (Mon-Fri) in the range: 2024-01-10, 2024-01-11"
        " (data source: the test store)"
    ) in out
    (report,) = desk.reports.glob("*.json")
    data = json.loads(report.read_text())
    assert data["missing_trade_days"] == ["2024-01-10", "2024-01-11"]
    assert data["data_source"] == "the test store"
    (markdown,) = desk.reports.glob("*.md")
    assert "no bars on 2 FX trade dates" in markdown.read_text()


def test_backtest_sizes_with_the_risk_policy(tmp_path: Path) -> None:
    desk = Desk(tmp_path, full_store(), policy_loader=lambda: policy(risk_pct="0.25"))
    spec = write_spec(tmp_path / "mine.yaml", name="mine")
    assert desk("backtest", str(spec)) == 0
    (report,) = desk.reports.glob("*.json")
    assert json.loads(report.read_text())["config"]["risk_pct"] == 0.25


def test_backtest_refuses_to_run_without_a_valid_risk_policy(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    def broken() -> RiskPolicy:
        raise RiskPolicyError("config/risk.yaml: per_trade.risk_pct is missing")

    store = full_store()
    desk = Desk(tmp_path, store, policy_loader=broken)
    spec = write_spec(tmp_path / "mine.yaml", name="mine")
    assert desk("backtest", str(spec)) == 1
    assert "risk policy" in capsys.readouterr().err
    assert store.calls == []


def test_backtest_range_is_utc_days_end_inclusive(desk: Desk) -> None:
    spec = write_spec(inbox(desk) / "mine.yaml", name="mine")
    assert desk("backtest", str(spec), "--start", "2024-01-10", "--end", "2024-02-20") == 0
    assert desk.store.calls == [
        (
            "EURUSD",
            Timeframe.H4,
            datetime(2024, 1, 10, tzinfo=UTC),
            datetime(2024, 2, 21, tzinfo=UTC),
        )
    ]


def test_backtest_pair_overrides_the_spec(desk: Desk) -> None:
    spec = write_spec(inbox(desk) / "mine.yaml", name="mine")
    assert desk("backtest", str(spec), "--pair", "GBPUSD") == 0
    assert [c[0] for c in desk.store.calls] == ["GBPUSD"]


def test_backtest_runs_every_pair_of_the_spec(desk: Desk) -> None:
    spec = write_spec(inbox(desk) / "mine.yaml", name="mine", pairs=["EURUSD", "GBPUSD"])
    assert desk("backtest", str(spec)) == 0
    assert len(list(desk.reports.glob("*.md"))) == 2


def test_backtest_without_bars_says_what_to_fetch(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    desk = Desk(tmp_path, FakeStore({}))
    spec = write_spec(tmp_path / "mine.yaml", name="mine")
    assert desk("backtest", str(spec)) == 1
    err = capsys.readouterr().err
    assert "Market data → Update" in err and "desk data fetch" not in err


def test_backtest_refuses_an_invalid_spec(desk: Desk, capsys: pytest.CaptureFixture[str]) -> None:
    spec = write_spec(inbox(desk) / "mine.yaml", name="mine", timeframe="H2")
    assert desk("backtest", str(spec)) == 1
    assert "timeframe:" in capsys.readouterr().err
    assert desk.store.calls == []


def test_backtest_refuses_unmet_data_needs(desk: Desk, capsys: pytest.CaptureFixture[str]) -> None:
    spec = write_spec(
        inbox(desk) / "mine.yaml",
        name="mine",
        filters=[{"block": "carry_filter", "params": {}}],
    )
    assert desk("backtest", str(spec)) == 1
    assert "rate_differential" in capsys.readouterr().err
    assert desk.store.calls == []


def test_backtest_unreadable_spec(desk: Desk, capsys: pytest.CaptureFixture[str]) -> None:
    assert desk("backtest", str(desk.root / "nope.yaml")) == 1
    assert "cannot read" in capsys.readouterr().err


@pytest.mark.parametrize("argv", [["backtest"], ["backtest", "x.yaml", "--baselines"]])
def test_backtest_needs_exactly_one_of_spec_or_baselines(desk: Desk, argv: list[str]) -> None:
    with pytest.raises(SystemExit) as exit_info:
        desk(*argv)
    assert exit_info.value.code == 2


# --- backtest --baselines -------------------------------------------------------------------


def test_backtest_baselines_runs_each_and_skips_unmet_data_needs(
    desk: Desk, capsys: pytest.CaptureFixture[str]
) -> None:
    assert desk("backtest", "--baselines") == 0
    out = capsys.readouterr().out
    assert (
        "SKIPPED daily_trend_carry: needs rate_differential data, which is not available yet" in out
    )
    names = sorted(p.name.split("-")[0] for p in desk.reports.glob("*.md"))
    assert names == ["bollinger_reversion", "ema_crossover", "london_breakout", "turtle_breakout"]
    timeframes = sorted(tf for _, tf, _, _ in desk.store.calls)
    assert timeframes == sorted([Timeframe.H1, Timeframe.H4, Timeframe.M15, Timeframe.D1])


def test_backtest_baselines_reports_invalid_baselines(
    desk: Desk, capsys: pytest.CaptureFixture[str]
) -> None:
    (desk.root / "strategies" / "baselines" / "broken.yaml").write_text("name: [\n")
    assert desk("backtest", "--baselines") == 1
    assert "broken.yaml" in capsys.readouterr().err


def test_the_store_is_only_built_when_needed(tmp_path: Path) -> None:
    built: list[bool] = []

    def store_factory() -> FakeStore:
        built.append(True)
        return FakeStore({})

    parser = argparse.ArgumentParser(prog="desk")
    commands = parser.add_subparsers(required=True)
    register(commands, lambda: FAKE_REGISTRY, store_factory, strategies_root=tmp_path)
    args = parser.parse_args(["strategy", "validate", str(tmp_path)])
    assert args.handler(args) == 0
    assert built == []


def test_backtest_warns_in_one_line_when_a_loss_limit_was_hit(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    tight = policy(loss_limits={"daily_pct": "0.2", "weekly_pct": "0.5", "max_drawdown_pct": "1"})
    desk = Desk(tmp_path, full_store(), policy_loader=lambda: tight)
    spec = write_spec(tmp_path / "mine.yaml", name="mine")
    assert desk("backtest", str(spec)) == 0
    lines = [ln for ln in capsys.readouterr().out.splitlines() if "loss limits hit" in ln]
    assert len(lines) == 1
    assert lines[0].startswith("  warning: loss limits hit:")


def test_backtest_prints_no_limit_warning_when_none_was_hit(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    wide = policy(loss_limits={"daily_pct": "50", "weekly_pct": "60", "max_drawdown_pct": "90"})
    desk = Desk(tmp_path, full_store(), policy_loader=lambda: wide)
    spec = write_spec(tmp_path / "mine.yaml", name="mine")
    assert desk("backtest", str(spec)) == 0
    assert "loss limits hit" not in capsys.readouterr().out
