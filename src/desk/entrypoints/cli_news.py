"""Developer CLI for intelligence data: `desk news status`, `fetch`, `import-calendar`,
`import-rates`."""

import argparse
import sys
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from desk.intelligence.application.ingest import refresh_intelligence, snapshot_for_pair
from desk.intelligence.application.ports import CotFeed, NewsFeed, RateFeed
from desk.intelligence.infrastructure.calendar_io import parse_calendar_csv, parse_calendar_json
from desk.intelligence.infrastructure.cot_feed import CFTC_FIN_FUT_URL, HttpCftcCotFeed
from desk.intelligence.infrastructure.rate_feeds import FredRateFeed, parse_rates_csv
from desk.intelligence.infrastructure.rss_feeds import ecb_press_feed, fed_press_feed
from desk.intelligence.infrastructure.sqlite_store import SqliteIntelligenceStore
from desk.risk.domain.policy import RiskPolicy
from desk.risk.infrastructure.policy_file import RiskPolicyError, load_risk_policy
from desk.shared.infrastructure.database import DEFAULT_DB_PATH, connect, migrate


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _default_news_feeds() -> tuple[NewsFeed, ...]:
    return (fed_press_feed(), ecb_press_feed())


def _default_rate_feeds() -> tuple[RateFeed, ...]:
    return (
        FredRateFeed(currency="USD", series_id="DFF"),
        FredRateFeed(currency="EUR", series_id="ECBDFR"),
    )


def _default_cot_feeds() -> tuple[CotFeed, ...]:
    return (HttpCftcCotFeed(url=CFTC_FIN_FUT_URL),)


def register(
    subparsers: Any,  # argparse's _SubParsersAction, which has no public type
    *,
    policy_loader: Callable[[], RiskPolicy] = load_risk_policy,
    clock: Callable[[], datetime] = _utc_now,
    news_feeds_factory: Callable[[], Sequence[NewsFeed]] = _default_news_feeds,
    rate_feeds_factory: Callable[[], Sequence[RateFeed]] = _default_rate_feeds,
    cot_feeds_factory: Callable[[], Sequence[CotFeed]] = _default_cot_feeds,
) -> None:
    cli = _NewsCli(
        policy_loader=policy_loader,
        clock=clock,
        news_feeds_factory=news_feeds_factory,
        rate_feeds_factory=rate_feeds_factory,
        cot_feeds_factory=cot_feeds_factory,
    )
    news = subparsers.add_parser(
        "news", help="intelligence feeds, economic calendar, macro rates, and status"
    )
    commands = news.add_subparsers(required=True)

    status = commands.add_parser("status", help="show stored intelligence counts and pair snapshot")
    status.add_argument("--symbol", default="EURUSD", help="FX pair (default: EURUSD)")
    status.add_argument("--db", type=Path, default=DEFAULT_DB_PATH)
    status.set_defaults(handler=cli.status)

    fetch = commands.add_parser("fetch", help="fetch official news, rate, and COT feeds")
    fetch.add_argument("--db", type=Path, default=DEFAULT_DB_PATH)
    fetch.set_defaults(handler=cli.fetch)

    imp_cal = commands.add_parser("import-calendar", help="import calendar CSV or JSON into SQLite")
    imp_cal.add_argument("path", type=Path, metavar="PATH")
    imp_cal.add_argument("--db", type=Path, default=DEFAULT_DB_PATH)
    imp_cal.set_defaults(handler=cli.import_calendar)

    imp_rates = commands.add_parser("import-rates", help="import policy-rate CSV into SQLite")
    imp_rates.add_argument("path", type=Path, metavar="PATH")
    imp_rates.add_argument("--db", type=Path, default=DEFAULT_DB_PATH)
    imp_rates.set_defaults(handler=cli.import_rates)


class _NewsCli:
    def __init__(
        self,
        *,
        policy_loader: Callable[[], RiskPolicy],
        clock: Callable[[], datetime],
        news_feeds_factory: Callable[[], Sequence[NewsFeed]],
        rate_feeds_factory: Callable[[], Sequence[RateFeed]],
        cot_feeds_factory: Callable[[], Sequence[CotFeed]],
    ) -> None:
        self._policy_loader = policy_loader
        self._clock = clock
        self._news_feeds_factory = news_feeds_factory
        self._rate_feeds_factory = rate_feeds_factory
        self._cot_feeds_factory = cot_feeds_factory

    def status(self, args: argparse.Namespace) -> int:
        try:
            policy = self._policy_loader()
        except RiskPolicyError as e:
            print(f"RISK CONFIG INVALID: {e}", file=sys.stderr)
            return 1

        conn = connect(args.db)
        try:
            migrate(conn)
            store = SqliteIntelligenceStore(conn)
            counts = store.counts()
            blackout = policy.news_blackout
            snap = snapshot_for_pair(
                store,
                args.symbol,
                self._clock(),
                min_impact=blackout.impact,
                minutes_before=blackout.minutes_before,
                minutes_after=blackout.minutes_after,
            )
        except ValueError as e:
            print(str(e), file=sys.stderr)
            return 1
        finally:
            conn.close()

        print(f"intelligence store ({args.db}):")
        for table, count in counts.items():
            print(f"  {table:<24} {count}")
        rate_str = "n/a" if snap.rate_diff_pct is None else f"{snap.rate_diff_pct:+.2f}%"
        print(f"snapshot {snap.symbol} as of {snap.as_of.isoformat()}:")
        print(
            f"  shock:     {snap.base_shock.currency}={snap.base_shock.level}"
            f"  {snap.quote_shock.currency}={snap.quote_shock.level}"
        )
        print(
            f"  blackout:  {snap.base_shock.currency}={'YES' if snap.base_blackout else 'no'}"
            f"  {snap.quote_shock.currency}={'YES' if snap.quote_blackout else 'no'}"
        )
        print(
            f"  scores:    rate_diff={rate_str} (rate={snap.rate_score:+.2f}"
            f" cal={snap.calendar_score:+.2f} news={snap.news_score:+.2f}"
            f" cot={snap.positioning_score:+.2f} mood={snap.risk_mood_score:+.2f})"
        )
        print(f"  headlines: {snap.headline_count}")
        return 0

    def fetch(self, args: argparse.Namespace) -> int:
        conn = connect(args.db)
        try:
            migrate(conn)
            store = SqliteIntelligenceStore(conn)
            summary = refresh_intelligence(
                store,
                news_feeds=self._news_feeds_factory(),
                rate_feeds=self._rate_feeds_factory(),
                cot_feeds=self._cot_feeds_factory(),
                now=self._clock(),
            )
        finally:
            conn.close()

        print(
            f"saved  news: {summary.news_saved}"
            f"  rates: {summary.rates_saved}"
            f"  cot: {summary.cot_saved}"
        )
        for err in summary.errors:
            print(f"source error: {err}", file=sys.stderr)
        return 0

    def import_calendar(self, args: argparse.Namespace) -> int:
        path: Path = args.path
        if not path.is_file():
            print(f"file not found: {path}", file=sys.stderr)
            return 1
        suffix = path.suffix.lower()
        try:
            text = path.read_text(encoding="utf-8")
            if suffix == ".json":
                events = parse_calendar_json(text)
            elif suffix == ".csv":
                events = parse_calendar_csv(text)
            else:
                print(
                    f"unsupported calendar file {path.name!r}: expected .csv or .json",
                    file=sys.stderr,
                )
                return 1
        except (OSError, ValueError) as e:
            print(f"failed to parse calendar {path}: {e}", file=sys.stderr)
            return 1

        conn = connect(args.db)
        try:
            migrate(conn)
            saved = SqliteIntelligenceStore(conn).save_calendar_events(events)
        finally:
            conn.close()
        print(f"saved {saved} calendar events from {path}")
        return 0

    def import_rates(self, args: argparse.Namespace) -> int:
        path: Path = args.path
        if not path.is_file():
            print(f"file not found: {path}", file=sys.stderr)
            return 1
        try:
            text = path.read_text(encoding="utf-8")
            observations = parse_rates_csv(text)
        except (OSError, ValueError) as e:
            print(f"failed to parse rates {path}: {e}", file=sys.stderr)
            return 1

        conn = connect(args.db)
        try:
            migrate(conn)
            saved = SqliteIntelligenceStore(conn).save_rates(observations)
        finally:
            conn.close()
        print(f"saved {saved} rate observations from {path}")
        return 0
