from datetime import UTC, date, datetime

import httpx

from desk.intelligence.infrastructure.cot_feed import (
    CFTC_FIN_FUT_URL,
    HttpCftcCotFeed,
    cot_published_at,
    parse_cftc_cot_csv,
)

CFTC_LEGACY_FIXTURE = (
    "Market_and_Exchange_Names,Report_Date_as_YYYY-MM-DD,CFTC_Contract_Market_Code,"
    "Open_Interest_All,NonComm_Positions_Long_All,NonComm_Positions_Short_All\n"
    "EURO FX - CHICAGO MERCANTILE EXCHANGE,2026-06-09,099741,650000,210000,150000\n"
    "U.S. DOLLAR INDEX - ICE FUTURES U.S.,2026-06-09,098662,40000,18000,22000\n"
    "GOLD - COMMODITY EXCHANGE INC.,2026-06-09,088691,500000,250000,100000\n"
)


def test_cot_published_at_is_friday_2030_utc_after_tuesday_report() -> None:
    tuesday = date(2026, 6, 9)
    assert tuesday.weekday() == 1  # Tuesday
    pub = cot_published_at(tuesday)
    assert pub == datetime(2026, 6, 12, 20, 30, tzinfo=UTC)
    assert pub.weekday() == 4  # Friday


def test_parse_cftc_cot_csv_filters_fx_contracts_and_sets_friday_release() -> None:
    obs = parse_cftc_cot_csv(CFTC_LEGACY_FIXTURE)
    assert len(obs) == 2
    by_ccy = {item.currency: item for item in obs}

    eur = by_ccy["EUR"]
    assert eur.report_date == date(2026, 6, 9)
    assert eur.published_at == datetime(2026, 6, 12, 20, 30, tzinfo=UTC)
    assert eur.net_noncommercial == 60_000
    assert eur.open_interest == 650_000

    usd = by_ccy["USD"]
    assert usd.net_noncommercial == -4_000
    assert usd.open_interest == 40_000


def test_http_cftc_cot_feed_offline_mock_transport() -> None:
    transport = httpx.MockTransport(lambda req: httpx.Response(200, text=CFTC_LEGACY_FIXTURE))
    with httpx.Client(transport=transport) as client:
        feed = HttpCftcCotFeed(url=CFTC_FIN_FUT_URL, client=client)
        obs = feed.fetch(datetime(2026, 6, 15, 0, 0, tzinfo=UTC))
    assert len(obs) == 2
    assert "publicreporting.cftc.gov/resource/gpe5-46if.csv" in CFTC_FIN_FUT_URL


def test_parse_cftc_cot_csv_socrata_lowercase_financial_futures() -> None:
    socrata_csv = (
        "market_and_exchange_names,report_date_as_yyyy_mm_dd,cftc_contract_market_code,"
        "open_interest_all,lev_money_positions_long_all,lev_money_positions_short_all\n"
        "EURO FX - CHICAGO MERCANTILE EXCHANGE,2026-06-09,099741,650000,140000,90000\n"
    )
    obs = parse_cftc_cot_csv(socrata_csv)
    assert len(obs) == 1
    assert obs[0].currency == "EUR"
    assert obs[0].report_date == date(2026, 6, 9)
    assert obs[0].published_at == datetime(2026, 6, 12, 20, 30, tzinfo=UTC)
    assert obs[0].net_noncommercial == 50_000
    assert obs[0].open_interest == 650_000


def test_parse_cftc_cot_csv_titlecase_tff_and_yymmdd() -> None:
    tff_csv = (
        "Market_and_Exchange_Names,As_of_Date_In_Form_YYMMDD,CFTC_Contract_Market_Code,"
        "Open_Interest_All,Lev_Money_Positions_Long_All,Lev_Money_Positions_Short_All\n"
        "BRITISH POUND - CHICAGO MERCANTILE EXCHANGE,260609,096742,200000,75000,100000\n"
    )
    obs = parse_cftc_cot_csv(tff_csv)
    assert len(obs) == 1
    assert obs[0].currency == "GBP"
    assert obs[0].report_date == date(2026, 6, 9)
    assert obs[0].net_noncommercial == -25_000
