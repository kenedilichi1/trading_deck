"""CFTC Commitments of Traders (COT) CSV parser and HTTP adapter."""

import csv
import io
from datetime import UTC, date, datetime, timedelta

import httpx

from desk.intelligence.domain.macro import CotObservation

USER_AGENT = "trading-desk/0.1 (private personal forex research; polite CFTC client)"

# Official CFTC Socrata CSV API for Traders in Financial Futures (with headers).
CFTC_FIN_FUT_URL = (
    "https://publicreporting.cftc.gov/resource/gpe5-46if.csv"
    "?$limit=5000&$order=report_date_as_yyyy_mm_dd%20DESC"
)

# Official CFTC contract market codes for major FX futures.
CFTC_CURRENCY_CODES: dict[str, str] = {
    "099741": "EUR",
    "098662": "USD",
    "096742": "GBP",
    "097741": "JPY",
    "232741": "AUD",
    "090741": "CAD",
    "092741": "CHF",
    "112741": "NZD",
}


def cot_published_at(report_date: date) -> datetime:
    """CFTC COT reports (Tuesday as-of) release the following Friday at 15:30 ET (20:30 UTC)."""
    days_until_friday = (4 - report_date.weekday()) % 7
    release_day = report_date + timedelta(days=days_until_friday)
    return datetime(release_day.year, release_day.month, release_day.day, 20, 30, tzinfo=UTC)


def _parse_int(raw: str | None) -> int:
    text = (raw or "").strip().replace(",", "")
    return int(float(text)) if text else 0


def _parse_report_date(row: dict[str, str]) -> date | None:
    iso = (
        row.get("report_date_as_yyyy_mm_dd") or row.get("report_date_as_yyyy-mm-dd") or ""
    ).strip()
    if iso:
        return date.fromisoformat(iso[:10])
    yymmdd = (row.get("as_of_date_in_form_yymmdd") or "").strip()
    if len(yymmdd) == 6 and yymmdd.isdigit():
        return datetime.strptime(yymmdd, "%y%m%d").replace(tzinfo=UTC).date()
    return None


def parse_cftc_cot_csv(
    csv_text: str,
    *,
    source: str = "cftc_cot",
) -> tuple[CotObservation, ...]:
    """Parse official CFTC Legacy or Financial Futures COT CSV for major FX currencies."""
    reader = csv.DictReader(io.StringIO(csv_text))
    observations: list[CotObservation] = []
    for raw_row in reader:
        row = {k.strip().lower(): (v or "") for k, v in raw_row.items() if k is not None}
        code = row.get("cftc_contract_market_code", "").strip().zfill(6)
        currency = CFTC_CURRENCY_CODES.get(code)
        if currency is None:
            continue

        report_dt = _parse_report_date(row)
        if report_dt is None:
            continue

        open_interest = _parse_int(row.get("open_interest_all"))
        if "noncomm_positions_long_all" in row and "noncomm_positions_short_all" in row:
            long_pos = _parse_int(row.get("noncomm_positions_long_all"))
            short_pos = _parse_int(row.get("noncomm_positions_short_all"))
        else:
            long_pos = _parse_int(row.get("lev_money_positions_long_all"))
            short_pos = _parse_int(row.get("lev_money_positions_short_all"))

        observations.append(
            CotObservation(
                currency=currency,
                report_date=report_dt,
                published_at=cot_published_at(report_dt),
                net_noncommercial=long_pos - short_pos,
                open_interest=max(0, open_interest),
                source=source,
            )
        )
    return tuple(observations)


class HttpCftcCotFeed:
    """HTTP adapter for CFTC COT CSV files implementing CotFeed."""

    def __init__(
        self,
        *,
        url: str,
        source_name: str = "cftc_cot",
        timeout_seconds: float = 20.0,
        client: httpx.Client | None = None,
    ) -> None:
        self.source_name = source_name
        self.url = url
        self._timeout = timeout_seconds
        self._client = client

    def fetch(self, now: datetime) -> tuple[CotObservation, ...]:
        del now
        headers = {"User-Agent": USER_AGENT, "Accept": "text/csv, text/plain"}
        if self._client is not None:
            resp = self._client.get(self.url, headers=headers, timeout=self._timeout)
            resp.raise_for_status()
            return parse_cftc_cot_csv(resp.text, source=self.source_name)

        with httpx.Client(follow_redirects=True) as client:
            resp = client.get(self.url, headers=headers, timeout=self._timeout)
            resp.raise_for_status()
            return parse_cftc_cot_csv(resp.text, source=self.source_name)
