import json
from collections import Counter
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest

from desk.research.application.backtest import (
    BacktestRun,
    backtest_bars,
    compare_with_baselines,
)
from desk.research.domain.config import BacktestConfig
from desk.research.infrastructure.report import REPORTS_DIR, write_report
from desk.shared.infrastructure.paths import REPO_ROOT
from tests.fake_blocks import FAKE_REGISTRY
from tests.research.application.test_backtest import BARS, POLICY, TIGHT, make_spec

NOW = datetime(2026, 12, 19, 10, 15, 30, tzinfo=UTC)


def a_run() -> BacktestRun:
    return backtest_bars(
        make_spec(), BARS, "EURUSD", FAKE_REGISTRY, BacktestConfig(), policy=POLICY
    )


def test_default_folder() -> None:
    assert REPORTS_DIR == REPO_ROOT / "reports" / "backtests"


def test_writes_markdown_and_json_named_by_strategy_pair_and_utc_time(tmp_path: Path) -> None:
    folder = tmp_path / "reports" / "backtests"
    paris = timezone(timedelta(hours=1))
    md, js = write_report(a_run(), None, folder, NOW.astimezone(paris))
    assert md == folder / "candidate-EURUSD-20261219T101530Z.md"
    assert js == folder / "candidate-EURUSD-20261219T101530Z.json"
    assert md.exists()
    assert js.exists()


def test_json_holds_provenance_metrics_and_every_trade(tmp_path: Path) -> None:
    run = a_run()
    _, js = write_report(run, None, tmp_path, NOW)
    data = json.loads(js.read_text())
    assert data["strategy"] == {"name": "candidate", "version": 1, "source": "example"}
    assert data["pair"] == "EURUSD"
    assert data["timeframe"] == "H4"
    assert data["net_of_costs"] is True
    assert data["data_hash"] == run.data_hash
    assert data["config"]["costs"] == {"commission_per_lot": 3.5, "slippage_pips": 0.2}
    assert data["period"]["bars"] == 800
    assert data["period"]["first_bar"] == "2024-01-01T00:00:00+00:00"
    assert data["spec"]["entry"]["block"] == "ma_cross"
    assert data["metrics"] == run.result.metrics.model_dump()
    assert len(data["trades"]) == len(run.result.trades)
    first = data["trades"][0]
    assert first["side"] == run.result.trades[0].side.value
    assert first["pnl"] == run.result.trades[0].pnl
    assert first["entry_time"] == run.result.trades[0].entry_time.isoformat()
    assert data["skipped"] == dict(Counter(s.reason for s in run.result.skipped))
    assert data["skipped"]["in_position"] > 0
    assert data["baseline_comparison"] is None
    assert data["equity_daily"][0]["equity"] == 10_000


def test_equity_daily_is_the_last_close_of_each_fx_trade_date(tmp_path: Path) -> None:
    run = a_run()
    _, js = write_report(run, None, tmp_path, NOW)
    daily = json.loads(js.read_text())["equity_daily"]
    equity = run.result.equity
    assert daily[0] == {
        "trade_date": None,  # the starting equity, before the first bar
        "time": equity.index[0].isoformat(),
        "equity": 10_000,
    }
    # 4-hourly bars from Monday 00:00 UTC close at 04:00, ..., 20:00, 00:00 UTC. The roll is
    # 17:00 New York (22:00 UTC), so 20:00 is Monday's last close and 00:00 is Tuesday's.
    assert daily[1] == {
        "trade_date": "2024-01-01",
        "time": "2024-01-01T20:00:00+00:00",
        "equity": float(equity.loc["2024-01-01 20:00"]),
    }
    assert daily[2]["trade_date"] == "2024-01-02"
    assert daily[-1]["time"] == equity.index[-1].isoformat()


def test_markdown_says_net_of_costs_and_shows_metrics(tmp_path: Path) -> None:
    run = a_run()
    md, _ = write_report(run, None, tmp_path, NOW)
    text = md.read_text()
    assert text.startswith("# Backtest: candidate v1 on EURUSD H4")
    assert "net of spread, commission and slippage" in text
    assert "| Net P&L |" in text
    assert f"{run.result.metrics.net_pnl:,.2f} USD" in text
    assert run.data_hash in text
    assert "Not compared with a baseline." in text


def test_baseline_verdict_is_stated_plainly(tmp_path: Path) -> None:
    config = BacktestConfig()
    run = a_run()
    baselines = [make_spec("base_a", fast=10)]
    comparison = compare_with_baselines(run, BARS, baselines, FAKE_REGISTRY, config, policy=POLICY)
    md, js = write_report(run, comparison, tmp_path, NOW)
    assert comparison.verdict in md.read_text()
    assert json.loads(js.read_text())["baseline_comparison"]["verdict"] == comparison.verdict


def test_never_overwrites_a_report(tmp_path: Path) -> None:
    write_report(a_run(), None, tmp_path, NOW)
    with pytest.raises(FileExistsError):
        write_report(a_run(), None, tmp_path, NOW)


def test_naive_time_is_refused(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="timezone"):
        write_report(a_run(), None, tmp_path, datetime(2026, 12, 19))  # noqa: DTZ001


def tight_run() -> BacktestRun:
    return backtest_bars(make_spec(), BARS, "EURUSD", FAKE_REGISTRY, BacktestConfig(), policy=TIGHT)


def test_json_flags_every_limit_breach_with_its_time_and_equity(tmp_path: Path) -> None:
    run = tight_run()
    _, js = write_report(run, None, tmp_path, NOW)
    data = json.loads(js.read_text())
    assert data["limit_breaches"] == [
        {"limit": b.limit, "time": b.time.isoformat(), "equity": b.equity}
        for b in run.result.breaches
    ]
    assert {b["limit"] for b in data["limit_breaches"]} == {"daily", "weekly", "drawdown"}
    assert data["limit_warning"] == run.limit_warning
    assert data["skipped"].get("kill_switch", 0) + data["skipped"].get("daily_limit", 0) > 0


def test_json_has_an_empty_breach_list_when_no_limit_was_hit(tmp_path: Path) -> None:
    _, js = write_report(a_run(), None, tmp_path, NOW)
    data = json.loads(js.read_text())
    assert data["limit_breaches"] == []
    assert data["limit_warning"] is None


def test_markdown_lists_the_breaches(tmp_path: Path) -> None:
    run = tight_run()
    md, _ = write_report(run, None, tmp_path, NOW)
    text = md.read_text()
    assert "## Loss-limit breaches" in text
    first = run.result.breaches[0]
    assert f"| {first.limit} | {first.time:%Y-%m-%d %H:%M} | {first.equity:,.2f} |" in text
    assert "open positions kept their stops" in text


def test_markdown_says_so_when_no_limit_was_hit(tmp_path: Path) -> None:
    md, _ = write_report(a_run(), None, tmp_path, NOW)
    text = md.read_text()
    assert "## Loss-limit breaches" in text
    assert "None." in text.split("## Loss-limit breaches")[1].split("##")[0]
