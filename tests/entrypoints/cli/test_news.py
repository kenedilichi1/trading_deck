import argparse
import json
import sqlite3
from collections.abc import Sequence
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from desk.entrypoints import cli
from desk.entrypoints.cli import news as cli_news
from desk.entrypoints.cli import replay as replay_cli
from desk.entrypoints.cli import research as research_cli
from desk.entrypoints.runners.intelligence import default_cot_feeds
from desk.intelligence.domain.calendar import CalendarEvent, make_event_id
from desk.intelligence.domain.macro import CotObservation, RateObservation
from desk.intelligence.domain.news import NewsItem, classify_news
from desk.intelligence.infrastructure.sqlite_store import SqliteIntelligenceStore
from desk.market_data.domain.bar import Timeframe
from desk.market_data.infrastructure.parquet_store import ParquetBarStore
from desk.shared.infrastructure.database import connect, migrate
from desk.shared.infrastructure.paths import REPO_ROOT
from desk.strategies.domain.blocks.registry import BLOCKS
from tests.bar_fixtures import random_walk_bars
from tests.operations.replay_fixtures import ingested_store, m1_history
from tests.research.application.test_backtest import FakeStore
from tests.risk.risk_fixtures import policy

NOW = datetime(2026, 3, 18, 14, 0, tzinfo=UTC)
BASELINES = REPO_ROOT / "strategies" / "baselines"


class _FakeNewsFeed:
    def __init__(self, source_name: str, items: Sequence[NewsItem] = (), *, fail: bool = False):
        self.source_name = source_name
        self._items = tuple(items)
        self._fail = fail

    def fetch(self, now: datetime) -> tuple[NewsItem, ...]:
        del now
        if self._fail:
            raise RuntimeError("upstream timeout")
        return self._items


class _FakeRateFeed:
    def __init__(
        self, source_name: str, items: Sequence[RateObservation] = (), *, fail: bool = False
    ):
        self.source_name = source_name
        self._items = tuple(items)
        self._fail = fail

    def fetch(self, now: datetime) -> tuple[RateObservation, ...]:
        del now
        if self._fail:
            raise RuntimeError("rate service 503")
        return self._items


class _FakeCotFeed:
    def __init__(
        self, source_name: str, items: Sequence[CotObservation] = (), *, fail: bool = False
    ):
        self.source_name = source_name
        self._items = tuple(items)
        self._fail = fail

    def fetch(self, now: datetime) -> tuple[CotObservation, ...]:
        del now
        if self._fail:
            raise RuntimeError("cot unavailable")
        return self._items


def _news_parser(
    *,
    news_feeds: Sequence[_FakeNewsFeed] = (),
    rate_feeds: Sequence[_FakeRateFeed] = (),
    cot_feeds: Sequence[_FakeCotFeed] = (),
) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="desk")
    sub = parser.add_subparsers(required=True)
    cli_news.register(
        sub,
        policy_loader=lambda: policy(),
        clock=lambda: NOW,
        news_feeds_factory=lambda: tuple(news_feeds),
        rate_feeds_factory=lambda: tuple(rate_feeds),
        cot_feeds_factory=lambda: tuple(cot_feeds),
    )
    return parser


def _run(parser: argparse.ArgumentParser, *argv: str) -> int:
    args = parser.parse_args(list(argv))
    code: int = args.handler(args)
    return code


# --- desk news status ----------------------------------------------------------------------


def test_news_status_prints_counts_and_snapshot(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db = tmp_path / "desk.db"
    conn = connect(db)
    migrate(conn)
    store = SqliteIntelligenceStore(conn)
    store.save_rates(
        [
            RateObservation(
                currency="EUR",
                observed_at=datetime(2026, 3, 1, 0, 0, tzinfo=UTC),
                rate_pct=3.5,
                source="fred_ecbdfr",
            ),
            RateObservation(
                currency="USD",
                observed_at=datetime(2026, 3, 1, 0, 0, tzinfo=UTC),
                rate_pct=5.0,
                source="fred_dff",
            ),
        ]
    )
    conn.close()

    parser = _news_parser()
    assert _run(parser, "news", "status", "--symbol", "EURUSD", "--db", str(db)) == 0
    out = capsys.readouterr().out
    assert "news_items" in out
    assert "calendar_events" in out
    assert "rate_observations" in out
    assert "cot_observations" in out
    assert "risk_mood_observations" in out
    assert "shock_alerts" in out
    assert "EURUSD" in out
    assert "-1.50%" in out


def test_news_subcommand_is_wired_into_main_cli(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db = tmp_path / "desk.db"
    assert cli.main(["news", "status", "--symbol", "EURUSD", "--db", str(db)]) == 0
    out = capsys.readouterr().out
    assert "EURUSD" in out


# --- desk news fetch -----------------------------------------------------------------------


def test_news_fetch_persists_feeds_and_survives_per_source_errors(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db = tmp_path / "desk.db"
    item = classify_news(
        source="fed_rss",
        external_key="fed-1",
        published_at=datetime(2026, 3, 18, 13, 0, tzinfo=UTC),
        fetched_at=NOW,
        title="Federal Reserve signals steady inflation outlook",
    )
    rate = RateObservation(
        currency="USD",
        observed_at=datetime(2026, 3, 17, 0, 0, tzinfo=UTC),
        rate_pct=5.25,
        source="fred_dff",
    )
    cot = CotObservation(
        currency="EUR",
        report_date=date(2026, 3, 10),
        published_at=datetime(2026, 3, 13, 20, 30, tzinfo=UTC),
        net_noncommercial=25_000,
        open_interest=500_000,
        source="cftc_cot",
    )
    parser = _news_parser(
        news_feeds=[
            _FakeNewsFeed("fed_rss", [item]),
            _FakeNewsFeed("ecb_rss", fail=True),
        ],
        rate_feeds=[_FakeRateFeed("fred_dff", [rate])],
        cot_feeds=[_FakeCotFeed("cftc_cot", [cot])],
    )

    assert _run(parser, "news", "fetch", "--db", str(db)) == 0
    captured = capsys.readouterr()
    assert "news: 1" in captured.out
    assert "rates: 1" in captured.out
    assert "cot: 1" in captured.out
    assert "ecb_rss" in captured.err

    conn = connect(db)
    counts = SqliteIntelligenceStore(conn).counts()
    conn.close()
    assert counts["news_items"] == 1
    assert counts["rate_observations"] == 1
    assert counts["cot_observations"] == 1


# --- desk news import-calendar & import-rates ----------------------------------------------


def test_news_import_calendar_csv_and_json_are_idempotent(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db = tmp_path / "desk.db"
    csv_file = tmp_path / "cal.csv"
    csv_file.write_text(
        "currency,title,impact,scheduled_at,actual,forecast,previous,unit\n"
        "USD,US CPI YoY,high,2026-03-18T12:30:00Z,3.1,3.0,2.9,%\n"
    )
    json_file = tmp_path / "cal.json"
    json_file.write_text(
        json.dumps(
            {
                "events": [
                    {
                        "currency": "EUR",
                        "title": "ECB Rate Decision",
                        "impact": "high",
                        "scheduled_at": "2026-03-19T13:15:00Z",
                    }
                ]
            }
        )
    )

    parser = _news_parser()
    assert _run(parser, "news", "import-calendar", str(csv_file), "--db", str(db)) == 0
    assert "1" in capsys.readouterr().out
    # Re-importing the same CSV is idempotent.
    assert _run(parser, "news", "import-calendar", str(csv_file), "--db", str(db)) == 0
    assert _run(parser, "news", "import-calendar", str(json_file), "--db", str(db)) == 0
    assert "1" in capsys.readouterr().out

    conn = connect(db)
    counts = SqliteIntelligenceStore(conn).counts()
    conn.close()
    assert counts["calendar_events"] == 2


def test_news_import_calendar_rejects_unsupported_suffix(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db = tmp_path / "desk.db"
    bad_file = tmp_path / "cal.txt"
    bad_file.write_text("not calendar")
    parser = _news_parser()
    assert _run(parser, "news", "import-calendar", str(bad_file), "--db", str(db)) == 1
    assert ".csv" in capsys.readouterr().err or ".json" in capsys.readouterr().err


def test_news_import_rates_csv_is_idempotent(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db = tmp_path / "desk.db"
    rates_file = tmp_path / "rates.csv"
    rates_file.write_text(
        "currency,observed_at,rate_pct,source\n"
        "USD,2024-01-01,5.33,fred_dff\n"
        "EUR,2024-01-01,4.00,fred_ecbdfr\n"
    )
    parser = _news_parser()
    assert _run(parser, "news", "import-rates", str(rates_file), "--db", str(db)) == 0
    assert "2" in capsys.readouterr().out
    assert _run(parser, "news", "import-rates", str(rates_file), "--db", str(db)) == 0

    conn = connect(db)
    counts = SqliteIntelligenceStore(conn).counts()
    conn.close()
    assert counts["rate_observations"] == 2


# --- Replay with --intelligence-db ---------------------------------------------------------


@pytest.fixture(scope="module")
def replay_store(tmp_path_factory: pytest.TempPathFactory) -> ParquetBarStore:
    return ingested_store(tmp_path_factory.mktemp("replay_bars"), m1_history(8, seed=1))


def test_replay_with_intelligence_db_blocks_entry_during_blackout(
    tmp_path: Path, replay_store: ParquetBarStore
) -> None:
    replays_dir = tmp_path / "replays"
    parser = argparse.ArgumentParser(prog="desk")
    replay_cli.register(
        parser.add_subparsers(required=True),
        registry_factory=lambda: BLOCKS,
        store_factory=lambda: replay_store,
        replays_dir=replays_dir,
        policy_loader=lambda: policy(),
    )

    spec = str(BASELINES / "london_breakout.yaml")
    # 1. Baseline replay without intelligence DB: find a timestamp where a decision was taken.
    assert (
        _run(
            parser,
            "replay",
            spec,
            "--start",
            "2024-01-08",
            "--end",
            "2024-01-19",
            "--account-id",
            "no-intel",
        )
        == 0
    )
    conn_base = sqlite3.connect(replays_dir / "no-intel.db")
    taken_rows = conn_base.execute(
        "SELECT time FROM decisions WHERE outcome = 'taken' ORDER BY time ASC"
    ).fetchall()
    conn_base.close()
    assert len(taken_rows) > 0
    first_taken_time = datetime.fromisoformat(taken_rows[0][0]).astimezone(UTC)

    # 2. Seed an intelligence DB with a high-impact USD calendar event right at first_taken_time.
    intel_db = tmp_path / "intel.db"
    intel_conn = connect(intel_db)
    migrate(intel_conn)
    SqliteIntelligenceStore(intel_conn).save_calendar_events(
        [
            CalendarEvent(
                event_id=make_event_id("test", "USD", first_taken_time, "US CPI"),
                source="test",
                currency="USD",
                title="US CPI",
                impact="high",
                scheduled_at=first_taken_time,
            )
        ]
    )
    intel_conn.close()

    # 3. Replay with --intelligence-db: that entry must now be blocked_by_risk.
    assert (
        _run(
            parser,
            "replay",
            spec,
            "--start",
            "2024-01-08",
            "--end",
            "2024-01-19",
            "--account-id",
            "with-intel",
            "--intelligence-db",
            str(intel_db),
        )
        == 0
    )
    conn_intel = sqlite3.connect(replays_dir / "with-intel.db")
    blocked_rows = conn_intel.execute(
        "SELECT outcome, payload FROM decisions WHERE time = ?",
        (taken_rows[0][0],),
    ).fetchall()
    conn_intel.close()
    assert blocked_rows
    assert blocked_rows[0][0] == "blocked_by_risk"
    assert "blackout" in blocked_rows[0][1].lower()


def test_replay_with_intelligence_db_runs_carry_strategy(
    tmp_path: Path, replay_store: ParquetBarStore
) -> None:
    intel_db = tmp_path / "intel.db"
    intel_conn = connect(intel_db)
    migrate(intel_conn)
    SqliteIntelligenceStore(intel_conn).save_rates(
        [
            RateObservation(
                currency="EUR",
                observed_at=datetime(2024, 1, 1, 0, 0, tzinfo=UTC),
                rate_pct=4.5,
                source="fred_ecbdfr",
            ),
            RateObservation(
                currency="USD",
                observed_at=datetime(2024, 1, 1, 0, 0, tzinfo=UTC),
                rate_pct=3.0,
                source="fred_dff",
            ),
        ]
    )
    intel_conn.close()

    replays_dir = tmp_path / "replays"
    parser = argparse.ArgumentParser(prog="desk")
    replay_cli.register(
        parser.add_subparsers(required=True),
        registry_factory=lambda: BLOCKS,
        store_factory=lambda: replay_store,
        replays_dir=replays_dir,
        policy_loader=lambda: policy(),
    )
    assert (
        _run(
            parser,
            "replay",
            str(BASELINES / "daily_trend_carry.yaml"),
            "--start",
            "2024-01-08",
            "--end",
            "2024-01-19",
            "--account-id",
            "carry-replay",
            "--intelligence-db",
            str(intel_db),
        )
        == 0
    )
    assert (replays_dir / "carry-replay.db").exists()


# --- Backtest with --intelligence-db -------------------------------------------------------


def test_backtest_with_intelligence_db_runs_daily_trend_carry(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    d1_bars = random_walk_bars(300, seed=7, freq="1D")
    store = FakeStore({("EURUSD", Timeframe.D1): d1_bars})

    intel_db = tmp_path / "intel.db"
    intel_conn = connect(intel_db)
    migrate(intel_conn)
    SqliteIntelligenceStore(intel_conn).save_rates(
        [
            RateObservation(
                currency="EUR",
                observed_at=datetime(2023, 1, 1, 0, 0, tzinfo=UTC),
                rate_pct=4.5,
                source="fred_ecbdfr",
            ),
            RateObservation(
                currency="USD",
                observed_at=datetime(2023, 1, 1, 0, 0, tzinfo=UTC),
                rate_pct=3.0,
                source="fred_dff",
            ),
        ]
    )
    intel_conn.close()

    parser = argparse.ArgumentParser(prog="desk")
    research_cli.register(
        parser.add_subparsers(required=True),
        registry_factory=lambda: BLOCKS,
        store_factory=lambda: store,
        strategies_root=REPO_ROOT / "strategies",
        reports_dir=tmp_path / "reports",
        clock=lambda: NOW,
        policy_loader=lambda: policy(),
    )

    # Without --intelligence-db, daily_trend_carry cannot run yet.
    assert _run(parser, "backtest", str(BASELINES / "daily_trend_carry.yaml")) == 1
    assert "rate_differential" in capsys.readouterr().err

    # With --intelligence-db, daily_trend_carry runs cleanly and writes a report.
    assert (
        _run(
            parser,
            "backtest",
            str(BASELINES / "daily_trend_carry.yaml"),
            "--intelligence-db",
            str(intel_db),
        )
        == 0
    )
    out = capsys.readouterr().out
    assert "daily_trend_carry EURUSD D1" in out


# --- Audit regressions: fail-closed DB, pair-currency rates, CFTC URL, baseline compare ---


def test_replay_fails_closed_when_intelligence_db_missing(
    tmp_path: Path, replay_store: ParquetBarStore, capsys: pytest.CaptureFixture[str]
) -> None:
    missing_db = tmp_path / "does_not_exist.db"
    replays_dir = tmp_path / "replays"
    parser = argparse.ArgumentParser(prog="desk")
    replay_cli.register(
        parser.add_subparsers(required=True),
        registry_factory=lambda: BLOCKS,
        store_factory=lambda: replay_store,
        replays_dir=replays_dir,
        policy_loader=lambda: policy(),
    )
    assert (
        _run(
            parser,
            "replay",
            str(BASELINES / "london_breakout.yaml"),
            "--start",
            "2024-01-08",
            "--end",
            "2024-01-19",
            "--account-id",
            "missing-intel",
            "--intelligence-db",
            str(missing_db),
        )
        == 1
    )
    assert not missing_db.exists()
    assert "not found" in capsys.readouterr().err.lower()


def test_backtest_fails_closed_when_intelligence_db_missing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    missing_db = tmp_path / "does_not_exist.db"
    store = FakeStore({("EURUSD", Timeframe.D1): random_walk_bars(300, seed=7, freq="1D")})
    parser = argparse.ArgumentParser(prog="desk")
    research_cli.register(
        parser.add_subparsers(required=True),
        registry_factory=lambda: BLOCKS,
        store_factory=lambda: store,
        strategies_root=REPO_ROOT / "strategies",
        reports_dir=tmp_path / "reports",
        clock=lambda: NOW,
        policy_loader=lambda: policy(),
    )
    assert (
        _run(
            parser,
            "backtest",
            str(BASELINES / "daily_trend_carry.yaml"),
            "--intelligence-db",
            str(missing_db),
        )
        == 1
    )
    assert not missing_db.exists()
    assert "not found" in capsys.readouterr().err.lower()


def test_replay_rejects_carry_strategy_when_one_pair_currency_missing_from_rates(
    tmp_path: Path, replay_store: ParquetBarStore, capsys: pytest.CaptureFixture[str]
) -> None:
    intel_db = tmp_path / "usd_only.db"
    intel_conn = connect(intel_db)
    migrate(intel_conn)
    SqliteIntelligenceStore(intel_conn).save_rates(
        [
            RateObservation(
                currency="USD",
                observed_at=datetime(2024, 1, 1, 0, 0, tzinfo=UTC),
                rate_pct=5.25,
                source="fred_dff",
            ),
        ]
    )
    intel_conn.close()

    replays_dir = tmp_path / "replays"
    parser = argparse.ArgumentParser(prog="desk")
    replay_cli.register(
        parser.add_subparsers(required=True),
        registry_factory=lambda: BLOCKS,
        store_factory=lambda: replay_store,
        replays_dir=replays_dir,
        policy_loader=lambda: policy(),
    )
    assert (
        _run(
            parser,
            "replay",
            str(BASELINES / "daily_trend_carry.yaml"),
            "--start",
            "2024-01-08",
            "--end",
            "2024-01-19",
            "--account-id",
            "missing-eur",
            "--intelligence-db",
            str(intel_db),
        )
        == 1
    )
    assert "rate_differential" in capsys.readouterr().err


def test_backtest_rejects_carry_strategy_when_one_pair_currency_missing_from_rates(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    intel_db = tmp_path / "usd_only.db"
    intel_conn = connect(intel_db)
    migrate(intel_conn)
    SqliteIntelligenceStore(intel_conn).save_rates(
        [
            RateObservation(
                currency="USD",
                observed_at=datetime(2023, 1, 1, 0, 0, tzinfo=UTC),
                rate_pct=5.25,
                source="fred_dff",
            ),
        ]
    )
    intel_conn.close()

    store = FakeStore({("EURUSD", Timeframe.D1): random_walk_bars(300, seed=7, freq="1D")})
    parser = argparse.ArgumentParser(prog="desk")
    research_cli.register(
        parser.add_subparsers(required=True),
        registry_factory=lambda: BLOCKS,
        store_factory=lambda: store,
        strategies_root=REPO_ROOT / "strategies",
        reports_dir=tmp_path / "reports",
        clock=lambda: NOW,
        policy_loader=lambda: policy(),
    )
    assert (
        _run(
            parser,
            "backtest",
            str(BASELINES / "daily_trend_carry.yaml"),
            "--intelligence-db",
            str(intel_db),
        )
        == 1
    )
    assert "rate_differential" in capsys.readouterr().err


def test_cli_news_uses_official_socrata_cftc_url() -> None:
    from desk.intelligence.infrastructure import cot_feed

    feeds = default_cot_feeds()
    assert len(feeds) == 1
    feed = feeds[0]
    assert isinstance(feed, cot_feed.HttpCftcCotFeed)
    assert feed.url == cot_feed.CFTC_FIN_FUT_URL
    assert "publicreporting.cftc.gov" in feed.url


def test_compare_with_baselines_includes_daily_trend_carry_when_rate_differential_given() -> None:
    import numpy as np

    from desk.research.application.backtest import (
        backtest_bars,
        backtest_config,
        compare_with_baselines,
    )
    from desk.strategies.domain.spec import validate_spec
    from desk.strategies.infrastructure.spec_file import YamlSpecFiles

    d1_bars = random_walk_bars(300, seed=7, freq="1D")
    rate_diff = np.full(len(d1_bars), 1.5, dtype=np.float64)

    carry_raw = YamlSpecFiles().load(BASELINES / "daily_trend_carry.yaml")
    assert isinstance(carry_raw, dict)
    carry_spec = validate_spec(carry_raw, BLOCKS).spec
    assert carry_spec is not None

    candidate_raw = dict(carry_raw)
    candidate_raw["name"] = "my_d1_candidate"
    candidate_raw["filters"] = []
    candidate_spec = validate_spec(candidate_raw, BLOCKS).spec
    assert candidate_spec is not None

    pol = policy()
    cfg = backtest_config(pol)
    run = backtest_bars(
        candidate_spec,
        d1_bars,
        "EURUSD",
        BLOCKS,
        cfg,
        policy=pol,
        rate_differential=rate_diff,
    )
    comparison = compare_with_baselines(
        run,
        d1_bars,
        [carry_spec],
        BLOCKS,
        cfg,
        policy=pol,
        rate_differential=rate_diff,
    )
    assert comparison.baseline == "daily_trend_carry"
    assert comparison.baseline_net_pnl is not None


# --- Replay with --assessment-config -------------------------------------------------------


def test_replay_with_assessment_config_skips_signals_below_threshold(
    tmp_path: Path, replay_store: ParquetBarStore
) -> None:
    cfg_path = tmp_path / "assessment.yaml"
    cfg_path.write_text("full_threshold: 0.9\nhalf_threshold: 0.8\n")

    replays_dir = tmp_path / "replays"
    parser = argparse.ArgumentParser(prog="desk")
    replay_cli.register(
        parser.add_subparsers(required=True),
        registry_factory=lambda: BLOCKS,
        store_factory=lambda: replay_store,
        replays_dir=replays_dir,
        policy_loader=lambda: policy(),
    )
    assert (
        _run(
            parser,
            "replay",
            str(BASELINES / "london_breakout.yaml"),
            "--start",
            "2024-01-08",
            "--end",
            "2024-01-19",
            "--account-id",
            "assessed-skip",
            "--assessment-config",
            str(cfg_path),
        )
        == 0
    )
    conn = sqlite3.connect(replays_dir / "assessed-skip.db")
    outcomes = [r[0] for r in conn.execute("SELECT outcome FROM decisions").fetchall()]
    fills = conn.execute("SELECT COUNT(*) FROM fills").fetchone()[0]
    conn.close()
    assert len(outcomes) > 0
    assert all(o == "skipped_by_desk" for o in outcomes)
    assert fills == 0


def test_replay_fails_closed_when_assessment_config_missing(
    tmp_path: Path, replay_store: ParquetBarStore, capsys: pytest.CaptureFixture[str]
) -> None:
    missing_cfg = tmp_path / "missing_assessment.yaml"
    replays_dir = tmp_path / "replays"
    parser = argparse.ArgumentParser(prog="desk")
    replay_cli.register(
        parser.add_subparsers(required=True),
        registry_factory=lambda: BLOCKS,
        store_factory=lambda: replay_store,
        replays_dir=replays_dir,
        policy_loader=lambda: policy(),
    )
    assert (
        _run(
            parser,
            "replay",
            str(BASELINES / "london_breakout.yaml"),
            "--start",
            "2024-01-08",
            "--end",
            "2024-01-19",
            "--account-id",
            "missing-assess",
            "--assessment-config",
            str(missing_cfg),
        )
        == 1
    )
    assert "not found" in capsys.readouterr().err.lower()


def test_replay_fails_closed_when_assessment_config_invalid(
    tmp_path: Path, replay_store: ParquetBarStore, capsys: pytest.CaptureFixture[str]
) -> None:
    bad_cfg = tmp_path / "bad_assessment.yaml"
    bad_cfg.write_text("not_a_valid_field: 123\n")
    replays_dir = tmp_path / "replays"
    parser = argparse.ArgumentParser(prog="desk")
    replay_cli.register(
        parser.add_subparsers(required=True),
        registry_factory=lambda: BLOCKS,
        store_factory=lambda: replay_store,
        replays_dir=replays_dir,
        policy_loader=lambda: policy(),
    )
    assert (
        _run(
            parser,
            "replay",
            str(BASELINES / "london_breakout.yaml"),
            "--start",
            "2024-01-08",
            "--end",
            "2024-01-19",
            "--account-id",
            "bad-assess",
            "--assessment-config",
            str(bad_cfg),
        )
        == 1
    )
    assert "assessment config" in capsys.readouterr().err.lower()
