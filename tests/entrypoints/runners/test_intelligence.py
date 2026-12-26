"""What the CLI and the dashboard's refresh job read, defined once."""

from desk.entrypoints.runners.intelligence import (
    default_intelligence_feeds,
    default_news_feeds,
)


def test_the_default_news_sources_are_the_official_central_bank_feeds() -> None:
    names = [feed.source_name for feed in default_news_feeds()]
    assert names == ["fed_rss", "fed_speech", "ecb_rss"]


def test_the_cli_and_the_refresh_job_read_the_same_news_sources() -> None:
    news, rates, cot = default_intelligence_feeds()
    assert [f.source_name for f in news] == [f.source_name for f in default_news_feeds()]
    assert len(rates) == 2
    assert len(cot) == 1
