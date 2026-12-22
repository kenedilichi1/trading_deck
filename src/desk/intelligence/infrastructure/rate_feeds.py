"""Policy-rate CSV parsers and FRED public series HTTP adapter."""

import csv
import io
from datetime import UTC, date, datetime, timedelta

import httpx

from desk.intelligence.domain.macro import RateObservation

FRED_CSV_URL_TEMPLATE = "https://fred.stlouisfed.org/graph/fredgraph.csv?id={series_id}"
USER_AGENT = "trading-desk/0.1 (private personal forex research; polite FRED client)"

_REQUIRED_RATE_COLUMNS = frozenset({"currency", "observed_at", "rate_pct"})


def _parse_rate_timestamp(raw: str) -> datetime:
    text = raw.strip()
    if len(text) == 10 and text[4] == "-" and text[7] == "-":
        # Stamp date-only rows at next day 00:00 UTC so day T's rate never leaks into day T.
        d = date.fromisoformat(text) + timedelta(days=1)
        return datetime(d.year, d.month, d.day, 0, 0, tzinfo=UTC)
    dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise ValueError(f"observed_at must be a YYYY-MM-DD date or timezone-aware ISO: {raw!r}")
    return dt.astimezone(UTC)


def parse_fred_csv(
    csv_text: str,
    currency: str,
    *,
    source: str = "fred",
) -> tuple[RateObservation, ...]:
    """Parse a 2-column FRED public CSV (`DATE,VALUE`), skipping missing `.` entries."""
    ccy = currency.strip().upper()
    reader = csv.reader(io.StringIO(csv_text))
    header = next(reader, None)
    if header is None:
        return ()

    observations: list[RateObservation] = []
    for row in reader:
        if len(row) < 2:
            continue
        raw_date = row[0].strip()
        raw_val = row[1].strip()
        if not raw_date or not raw_val or raw_val == ".":
            continue
        observations.append(
            RateObservation(
                currency=ccy,
                observed_at=_parse_rate_timestamp(raw_date),
                rate_pct=float(raw_val),
                source=source,
            )
        )
    return tuple(observations)


def parse_rates_csv(
    csv_text: str,
    *,
    default_source: str = "rates_csv",
) -> tuple[RateObservation, ...]:
    """Parse a generic `currency,observed_at,rate_pct[,source]` CSV."""
    reader = csv.DictReader(io.StringIO(csv_text))
    headers = {h.strip() for h in (reader.fieldnames or []) if h is not None}
    missing = sorted(_REQUIRED_RATE_COLUMNS - headers)
    if missing:
        raise ValueError(f"rates CSV missing required columns: {', '.join(missing)}")

    observations: list[RateObservation] = []
    for row in reader:
        if not any((v or "").strip() for v in row.values()):
            continue
        ccy = (row.get("currency") or "").strip().upper()
        if not ccy:
            raise ValueError("rates CSV row missing currency")
        raw_ts = (row.get("observed_at") or "").strip()
        if not raw_ts:
            raise ValueError("rates CSV row missing observed_at")
        raw_rate = (row.get("rate_pct") or "").strip()
        if not raw_rate:
            raise ValueError("rates CSV row missing rate_pct")
        src = (row.get("source") or "").strip() or default_source
        observations.append(
            RateObservation(
                currency=ccy,
                observed_at=_parse_rate_timestamp(raw_ts),
                rate_pct=float(raw_rate),
                source=src,
            )
        )
    return tuple(observations)


class FredRateFeed:
    """FRED public CSV rate feed implementing RateFeed (e.g. DFF for USD, ECBDFR for EUR)."""

    def __init__(
        self,
        *,
        currency: str,
        series_id: str,
        url: str | None = None,
        timeout_seconds: float = 15.0,
        client: httpx.Client | None = None,
    ) -> None:
        self.currency = currency.strip().upper()
        self.series_id = series_id.strip().upper()
        self.source_name = f"fred_{self.series_id.lower()}"
        self.url = url or FRED_CSV_URL_TEMPLATE.format(series_id=self.series_id)
        self._timeout = timeout_seconds
        self._client = client

    def fetch(self, now: datetime) -> tuple[RateObservation, ...]:
        del now
        headers = {"User-Agent": USER_AGENT, "Accept": "text/csv"}
        if self._client is not None:
            resp = self._client.get(self.url, headers=headers, timeout=self._timeout)
            resp.raise_for_status()
            return parse_fred_csv(resp.text, self.currency, source=self.source_name)

        with httpx.Client(follow_redirects=True) as client:
            resp = client.get(self.url, headers=headers, timeout=self._timeout)
            resp.raise_for_status()
            return parse_fred_csv(resp.text, self.currency, source=self.source_name)
