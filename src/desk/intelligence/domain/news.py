"""Pure news domain model, deterministic classifier, and deduplicator."""

import hashlib
import re
from collections.abc import Sequence
from datetime import datetime
from typing import Literal

from pydantic import Field

from desk.shared.domain.record import Record
from desk.shared.domain.time import UtcDatetime

NewsSeverity = Literal["normal", "elevated", "severe"]

MAJOR_CURRENCIES: tuple[str, ...] = ("USD", "EUR", "GBP", "JPY", "AUD", "CAD", "CHF", "NZD")

_CURRENCY_PATTERNS: dict[str, tuple[re.Pattern[str], ...]] = {
    "USD": tuple(
        re.compile(p, re.IGNORECASE)
        for p in (
            r"\busd\b",
            r"\bu\.?s\.?\s+dollar\b",
            r"\bgreenback\b",
            r"\bfederal\s+reserve\b",
            r"\bfed\b",
            r"\bfomc\b",
            r"\bpowell\b",
            r"\bu\.?s\.?\s+treasury\b",
            r"\bu\.?s\.?\s+cpi\b",
            r"\bnon-?farm\s+payrolls?\b",
            r"\bnfp\b",
            r"\bu\.?s\.?\s+economy\b",
            r"\bunited\s+states\b",
        )
    ),
    "EUR": tuple(
        re.compile(p, re.IGNORECASE)
        for p in (
            r"\beur\b",
            r"\beuro\b",
            r"\beurozone\b",
            r"\beuro\s+area\b",
            r"\becb\b",
            r"\beuropean\s+central\s+bank\b",
            r"\blagarde\b",
            r"\bbundesbank\b",
            r"\beurostat\b",
        )
    ),
    "GBP": tuple(
        re.compile(p, re.IGNORECASE)
        for p in (
            r"\bgbp\b",
            r"\bpound\b",
            r"\bsterling\b",
            r"\bboe\b",
            r"\bbank\s+of\s+england\b",
            r"\bbailey\b",
            r"\bu\.?k\.?\s+cpi\b",
            r"\bu\.?k\.?\s+economy\b",
            r"\bmpc\b",
        )
    ),
    "JPY": tuple(
        re.compile(p, re.IGNORECASE)
        for p in (
            r"\bjpy\b",
            r"\byen\b",
            r"\bboj\b",
            r"\bbank\s+of\s+japan\b",
            r"\bueda\b",
            r"\bkuroda\b",
            r"\bjapan\b",
        )
    ),
    "AUD": tuple(
        re.compile(p, re.IGNORECASE)
        for p in (
            r"\baud\b",
            r"\baussie\b",
            r"\baustralian\s+dollar\b",
            r"\brba\b",
            r"\breserve\s+bank\s+of\s+australia\b",
            r"\bbullock\b",
        )
    ),
    "CAD": tuple(
        re.compile(p, re.IGNORECASE)
        for p in (
            r"\bcad\b",
            r"\bloonie\b",
            r"\bcanadian\s+dollar\b",
            r"\bboc\b",
            r"\bbank\s+of\s+canada\b",
            r"\bmacklem\b",
        )
    ),
    "CHF": tuple(
        re.compile(p, re.IGNORECASE)
        for p in (
            r"\bchf\b",
            r"\bswiss\s+franc\b",
            r"\bsnb\b",
            r"\bswiss\s+national\s+bank\b",
            r"\bschlegel\b",
        )
    ),
    "NZD": tuple(
        re.compile(p, re.IGNORECASE)
        for p in (
            r"\bnzd\b",
            r"\bkiwi\b",
            r"\bnew\s+zealand\s+dollar\b",
            r"\brbnz\b",
            r"\breserve\s+bank\s+of\s+new\s+zealand\b",
        )
    ),
}

_PAIR_RE = re.compile(
    r"\b(" + "|".join(MAJOR_CURRENCIES) + r")/?(" + "|".join(MAJOR_CURRENCIES) + r")\b",
    re.IGNORECASE,
)

_EVENT_TAG_PATTERNS: dict[str, tuple[re.Pattern[str], ...]] = {
    "rate_decision": tuple(
        re.compile(p, re.IGNORECASE)
        for p in (
            r"\brate\s+decision\b",
            r"\binterest\s+rates?\b",
            r"\brate\s+hikes?\b",
            r"\brate\s+cuts?\b",
            r"\bbasis\s+points?\b",
            r"\bbps\b",
            r"\bpolicy\s+rate\b",
            r"\bdeposit\s+facility\b",
            r"\bfed\s+funds\b",
            r"\bmonetary\s+policy\s+(decisions?|statement)\b",
            r"\bfomc\s+statement\b",
            r"\bimplementation\s+note\b",
            r"\b(holds|keeps|raises|cuts)\s+rates?\b",
        )
    ),
    "inflation": tuple(
        re.compile(p, re.IGNORECASE)
        for p in (
            r"\binflation\b",
            r"\bcpi\b",
            r"\bpce\b",
            r"\bhicp\b",
            r"\bppi\b",
            r"\bconsumer\s+prices?\b",
            r"\bprice\s+pressures?\b",
            r"\bdeflation\b",
            r"\bdisinflation\b",
        )
    ),
    "employment": tuple(
        re.compile(p, re.IGNORECASE)
        for p in (
            r"\bemployment\b",
            r"\bunemployment\b",
            r"\bnon-?farm\s+payrolls?\b",
            r"\bnfp\b",
            r"\bjobless\b",
            r"\bjobs\s+report\b",
            r"\blabou?r\s+market\b",
            r"\bwages?\b",
            r"\bpayrolls?\b",
        )
    ),
    "gdp": tuple(
        re.compile(p, re.IGNORECASE)
        for p in (
            r"\bgdp\b",
            r"\bgross\s+domestic\s+product\b",
            r"\beconomic\s+growth\b",
            r"\brecession\b",
            r"\bcontraction\b",
        )
    ),
    "central_bank_speech": tuple(
        re.compile(p, re.IGNORECASE)
        for p in (
            r"\bspeech\b",
            r"\bremarks\b",
            r"\btestimony\b",
            r"\bpress\s+conference\b",
            r"\bspeaks\b",
            r"\bminutes\b",
            r"\bgovernor\b",
            r"\bchair\b",
            r"\bpresident\b",
        )
    ),
    "unscheduled": tuple(
        re.compile(p, re.IGNORECASE)
        for p in (
            r"\bunscheduled\b",
            r"\bemergency\s+(meeting|cut|hike|session|rate)\b",
            r"\binter-?meeting\b",
            r"\boff-?cycle\b",
            r"\bsurprise\s+(cut|hike)\b",
        )
    ),
    "geopolitical": tuple(
        re.compile(p, re.IGNORECASE)
        for p in (
            r"\bwar\b",
            r"\bsanctions?\b",
            r"\btariffs?\b",
            r"\bgeopolitical\b",
            r"\bconflict\b",
            r"\binvasion\b",
            r"\bmissile\b",
            r"\bmilitary\b",
            r"\btrade\s+war\b",
        )
    ),
    "intervention": tuple(
        re.compile(p, re.IGNORECASE)
        for p in (
            r"\bfx\s+intervention\b",
            r"\bcurrency\s+intervention\b",
            r"\bcurrency\s+peg\b",
            r"\bdevaluation\b",
            r"\bpeg\s+break\b",
        )
    ),
}

_HAWKISH_PATTERNS: tuple[re.Pattern[str], ...] = tuple(
    re.compile(p, re.IGNORECASE)
    for p in (
        r"\bhawkish\b",
        r"\brate\s+hikes?\b",
        r"\braises?\s+rates?\b",
        r"\btighten(?:ing|s)?\b",
        r"\bhigher\s+for\s+longer\b",
        r"\binflation\s+persists?\b",
        r"\bhotter\s+than\s+expected\b",
        r"\babove\s+expectations?\b",
        r"\bstronger\s+than\s+expected\b",
        r"\brestrictive\b",
        r"\bfurther\s+hikes?\b",
        r"\bupside\s+risks?\b",
        r"\binflationary\b",
        r"\boverheating\b",
        r"\bquantitative\s+tightening\b",
    )
)

_DOVISH_PATTERNS: tuple[re.Pattern[str], ...] = tuple(
    re.compile(p, re.IGNORECASE)
    for p in (
        r"\bdovish\b",
        r"\brate\s+cuts?\b",
        r"\bcuts?\s+rates?\b",
        r"\beas(?:ing|es|e)\b",
        r"\baccommodative\b",
        r"\bstimulus\b",
        r"\bquantitative\s+easing\b",
        r"\bbelow\s+expectations?\b",
        r"\bweaker\s+than\s+expected\b",
        r"\bcooler\s+than\s+expected\b",
        r"\bslowdown\b",
        r"\brecession\b",
        r"\bdisinflation\b",
        r"\bdownside\s+risks?\b",
        r"\bfurther\s+cuts?\b",
        r"\bpivot\b",
        r"\bsoft\s+landing\b",
    )
)

_SEVERE_PATTERNS: tuple[re.Pattern[str], ...] = tuple(
    re.compile(p, re.IGNORECASE)
    for p in (
        r"\bemergency\s+(meeting|cut|hike|session|rate|action)\b",
        r"\bunscheduled\b",
        r"\binter-?meeting\b",
        r"\bfx\s+intervention\b",
        r"\bcurrency\s+intervention\b",
        r"\bbank\s+failure\b",
        r"\bbank\s+run\b",
        r"\bsovereign\s+default\b",
        r"\bdebt\s+default\b",
        r"\bflash\s+crash\b",
        r"\bpeg\s+break\b",
        r"\bmarket\s+halt\b",
        r"\binvasion\b",
        r"\bnuclear\b",
        r"\bfinancial\s+crisis\b",
        r"\bsystemic\s+crisis\b",
        r"\bliquidity\s+crisis\b",
    )
)

_ELEVATED_PATTERNS: tuple[re.Pattern[str], ...] = tuple(
    re.compile(p, re.IGNORECASE)
    for p in (
        r"\bsurprise\b",
        r"\bunexpected\b",
        r"\bshock\b",
        r"\bplunges?\b",
        r"\bsurges?\b",
        r"\bsoars?\b",
        r"\btumbles?\b",
        r"\bslumps?\b",
        r"\btariffs?\b",
        r"\bsanctions?\b",
        r"\brecession\b",
        r"\bemergency\b",
    )
)

_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")


class NewsItem(Record):
    """Classified news headline with deterministic currency, event, tone, and severity tags."""

    item_id: str
    source: str
    published_at: UtcDatetime
    fetched_at: UtcDatetime
    title: str
    summary: str
    url: str
    currencies: tuple[str, ...]
    event_tags: tuple[str, ...]
    tone_score: float = Field(ge=-1.0, le=1.0, allow_inf_nan=False)
    severity: NewsSeverity


def make_item_id(source: str, external_key: str) -> str:
    """Deterministic SHA-256 hex digest identifying a news item from its source and key."""
    canonical = f"{source.strip().lower()}:{external_key.strip()}"
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


# An official feed speaks for one currency, whatever its titles happen to mention: the ECB's
# "Monetary policy decisions" never says "euro". Keyed by the source name the feed reports.
_ISSUER_CURRENCIES: dict[str, tuple[str, ...]] = {
    "ecb_rss": ("EUR",),
    "fed_rss": ("USD",),
    "fed_speech": ("USD",),
}


def _extract_currencies(text: str, source: str = "") -> tuple[str, ...]:
    found: set[str] = set(_ISSUER_CURRENCIES.get(source.strip().lower(), ()))
    for currency, patterns in _CURRENCY_PATTERNS.items():
        if any(pattern.search(text) for pattern in patterns):
            found.add(currency)
    for match in _PAIR_RE.finditer(text):
        base, quote = match.group(1).upper(), match.group(2).upper()
        if base != quote:
            found.add(base)
            found.add(quote)
    return tuple(sorted(found))


def _extract_event_tags(text: str) -> tuple[str, ...]:
    tags = [
        tag
        for tag, patterns in _EVENT_TAG_PATTERNS.items()
        if any(pattern.search(text) for pattern in patterns)
    ]
    return tuple(sorted(tags))


def _score_tone(text: str) -> float:
    hawk_hits = sum(1 for pattern in _HAWKISH_PATTERNS if pattern.search(text))
    dove_hits = sum(1 for pattern in _DOVISH_PATTERNS if pattern.search(text))
    total = hawk_hits + dove_hits
    if total == 0:
        return 0.0
    score = (hawk_hits - dove_hits) / (total + 1)
    return max(-1.0, min(1.0, round(score, 6)))


def _classify_severity(text: str, event_tags: tuple[str, ...]) -> NewsSeverity:
    if "unscheduled" in event_tags or any(pattern.search(text) for pattern in _SEVERE_PATTERNS):
        return "severe"
    if (
        "rate_decision" in event_tags
        or "geopolitical" in event_tags
        or "intervention" in event_tags
        or any(pattern.search(text) for pattern in _ELEVATED_PATTERNS)
    ):
        return "elevated"
    return "normal"


def classify_news(
    source: str,
    external_key: str,
    published_at: datetime,
    fetched_at: datetime,
    title: str,
    summary: str = "",
    url: str = "",
) -> NewsItem:
    """Deterministically tag currencies, event lexicon, hawkish/dovish tone, and severity."""
    currencies, event_tags, tone_score, severity = _classification(source, title, summary)
    return NewsItem(
        item_id=make_item_id(source, external_key),
        source=source,
        published_at=published_at,
        fetched_at=fetched_at,
        title=title,
        summary=summary,
        url=url,
        currencies=currencies,
        event_tags=event_tags,
        tone_score=tone_score,
        severity=severity,
    )


def _classification(
    source: str, title: str, summary: str
) -> tuple[tuple[str, ...], tuple[str, ...], float, NewsSeverity]:
    combined = f"{title}\n{summary}".strip()
    event_tags = _extract_event_tags(combined)
    return (
        _extract_currencies(combined, source),
        event_tags,
        _score_tone(combined),
        _classify_severity(combined, event_tags),
    )


def reclassify_news(item: NewsItem) -> NewsItem:
    """`item` with its currencies, tags, tone and severity worked out again by today's rules.

    Everything else about it, its id and when it was fetched included, stays as it was."""
    currencies, event_tags, tone_score, severity = _classification(
        item.source, item.title, item.summary
    )
    return item.model_copy(
        update={
            "currencies": currencies,
            "event_tags": event_tags,
            "tone_score": tone_score,
            "severity": severity,
        }
    )


def _normalize_title(title: str) -> str:
    return _NON_ALNUM_RE.sub(" ", title.lower()).strip()


def _titles_near_duplicate(norm_a: str, norm_b: str) -> bool:
    if not norm_a or not norm_b:
        return False
    if norm_a == norm_b:
        return True
    tokens_a = set(norm_a.split())
    tokens_b = set(norm_b.split())
    union = tokens_a | tokens_b
    if not union:
        return False
    return (len(tokens_a & tokens_b) / len(union)) >= 0.8


def deduplicate_items(
    items: Sequence[NewsItem],
    *,
    window_hours: float = 2.0,
) -> tuple[NewsItem, ...]:
    """Remove exact duplicate IDs and near-duplicate titles within window_hours.

    Near-duplicates must share at least one currency. Always keeps earliest published_at.
    """
    if window_hours < 0:
        raise ValueError("window_hours must be non-negative")

    ordered = sorted(items, key=lambda item: (item.published_at, item.fetched_at, item.item_id))
    window_seconds = window_hours * 3600.0
    seen_ids: set[str] = set()
    kept: list[tuple[NewsItem, str, frozenset[str]]] = []

    for item in ordered:
        if item.item_id in seen_ids:
            continue
        norm_title = _normalize_title(item.title)
        item_ccys = frozenset(c.upper() for c in item.currencies)

        is_dup = False
        for existing, existing_norm, existing_ccys in kept:
            delta_s = abs((item.published_at - existing.published_at).total_seconds())
            if delta_s > window_seconds:
                continue
            if not (item_ccys & existing_ccys):
                continue
            if _titles_near_duplicate(norm_title, existing_norm):
                is_dup = True
                break

        if not is_dup:
            seen_ids.add(item.item_id)
            kept.append((item, norm_title, item_ccys))

    return tuple(entry[0] for entry in kept)
