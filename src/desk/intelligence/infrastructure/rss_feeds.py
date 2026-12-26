"""Official RSS 2.0 / Atom news feed parser and polite HTTP adapter."""

import email.utils
import re
import xml.etree.ElementTree as ET
from datetime import UTC, datetime
from urllib.parse import urlsplit

import httpx

from desk.intelligence.domain.news import NewsItem, classify_news

FED_PRESS_URL = "https://www.federalreserve.gov/feeds/press_monetary.xml"
FED_SPEECHES_URL = "https://www.federalreserve.gov/feeds/speeches_and_testimony.xml"
ECB_PRESS_URL = "https://www.ecb.europa.eu/rss/press.html"
USER_AGENT = "trading-desk/0.1 (private personal forex research; polite RSS client)"

_HTML_TAG_RE = re.compile(r"<[^>]+>")
_SPACE_RE = re.compile(r"\s+")


def _strip_html(raw: str) -> str:
    cleaned = _HTML_TAG_RE.sub(" ", raw)
    return _SPACE_RE.sub(" ", cleaned).strip()


def _local_tag(tag: str) -> str:
    if "}" in tag:
        return tag.split("}", 1)[1]
    return tag


def _child_text(elem: ET.Element, *names: str) -> str:
    for child in elem:
        if _local_tag(child.tag) in names:
            return (child.text or "").strip()
    return ""


def _sanitize_url(raw: str) -> str:
    """Keep only http:// or https:// URLs with a host; strip unsafe schemes to empty."""
    cleaned = raw.strip()
    if not cleaned:
        return ""
    parsed = urlsplit(cleaned)
    if parsed.scheme.lower() in ("http", "https") and parsed.netloc:
        return cleaned
    return ""


def _atom_link(elem: ET.Element) -> str:
    for child in elem:
        if _local_tag(child.tag) == "link":
            href = child.attrib.get("href", "").strip()
            if href:
                return href
            if child.text and child.text.strip():
                return child.text.strip()
    return ""


def _parse_feed_datetime(raw: str, fallback: datetime) -> datetime:
    text = raw.strip()
    if not text:
        return fallback.astimezone(UTC)
    # Try ISO 8601 first (Atom / Dublin Core)
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        return dt.astimezone(UTC)
    except ValueError:
        pass
    # Try RFC 2822 (RSS 2.0 pubDate)
    try:
        dt = email.utils.parsedate_to_datetime(text)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        return dt.astimezone(UTC)
    except (TypeError, ValueError):
        return fallback.astimezone(UTC)


def parse_rss_xml(xml_text: str, source: str, fetched_at: datetime) -> tuple[NewsItem, ...]:
    """Parse RSS 2.0 or Atom XML into classified NewsItem records."""
    if fetched_at.tzinfo is None or fetched_at.utcoffset() is None:
        raise ValueError("fetched_at must be timezone-aware")
    fetched_utc = fetched_at.astimezone(UTC)

    root = ET.fromstring(xml_text)
    root_name = _local_tag(root.tag).lower()

    entries: list[ET.Element] = []
    is_atom = root_name == "feed"
    if is_atom:
        entries = [child for child in root if _local_tag(child.tag) == "entry"]
    else:
        for elem in root.iter():
            if _local_tag(elem.tag) == "item":
                entries.append(elem)

    items: list[NewsItem] = []
    for entry in entries:
        title = _strip_html(_child_text(entry, "title"))
        if not title:
            continue
        if is_atom:
            raw_url = _atom_link(entry)
            url = _sanitize_url(raw_url)
            summary = _strip_html(_child_text(entry, "summary", "content"))
            raw_date = _child_text(entry, "published", "updated")
            external_key = _child_text(entry, "id") or raw_url or title
        else:
            raw_url = _child_text(entry, "link")
            url = _sanitize_url(raw_url)
            summary = _strip_html(_child_text(entry, "description", "summary"))
            raw_date = _child_text(entry, "pubDate", "date", "updated")
            external_key = _child_text(entry, "guid") or raw_url or title

        published_at = _parse_feed_datetime(raw_date, fetched_utc)
        items.append(
            classify_news(
                source=source,
                external_key=external_key,
                published_at=published_at,
                fetched_at=fetched_utc,
                title=title,
                summary=summary,
                url=url,
            )
        )
    return tuple(items)


class HttpRssNewsFeed:
    """Polite HTTP RSS/Atom feed client implementing NewsFeed."""

    def __init__(
        self,
        *,
        source_name: str,
        url: str,
        timeout_seconds: float = 15.0,
        client: httpx.Client | None = None,
    ) -> None:
        self.source_name = source_name
        self.url = url
        self._timeout = timeout_seconds
        self._client = client

    def fetch(self, now: datetime) -> tuple[NewsItem, ...]:
        headers = {"User-Agent": USER_AGENT, "Accept": "application/rss+xml, application/xml"}
        if self._client is not None:
            resp = self._client.get(self.url, headers=headers, timeout=self._timeout)
            resp.raise_for_status()
            return parse_rss_xml(resp.text, self.source_name, now)

        with httpx.Client(follow_redirects=True) as client:
            resp = client.get(self.url, headers=headers, timeout=self._timeout)
            resp.raise_for_status()
            return parse_rss_xml(resp.text, self.source_name, now)


def fed_press_feed(*, client: httpx.Client | None = None) -> HttpRssNewsFeed:
    return HttpRssNewsFeed(source_name="fed_rss", url=FED_PRESS_URL, client=client)


def fed_speeches_feed(*, client: httpx.Client | None = None) -> HttpRssNewsFeed:
    return HttpRssNewsFeed(source_name="fed_speech", url=FED_SPEECHES_URL, client=client)


def ecb_press_feed(*, client: httpx.Client | None = None) -> HttpRssNewsFeed:
    return HttpRssNewsFeed(source_name="ecb_rss", url=ECB_PRESS_URL, client=client)
