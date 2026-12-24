"""Offline tests for cTrader JSON-over-SSL account discovery parsing."""

import pytest

from desk.trading.infrastructure.ctrader.accounts import (
    AccountDiscoveryError,
    parse_accounts_response,
)


def test_parse_accounts_response_extracts_ctid_and_mode() -> None:
    msg = {
        "payloadType": 2150,
        "payload": {
            "ctidTraderAccount": [
                {
                    "ctidTraderAccountId": 40123456,
                    "isLive": False,
                    "traderLogin": 1234567,
                    "brokerTitleShort": "Pepperstone",
                },
                {
                    "ctidTraderAccountId": 40999999,
                    "isLive": True,
                    "traderLogin": 7654321,
                    "brokerTitleShort": "Pepperstone",
                },
            ]
        },
    }
    accounts = parse_accounts_response(msg)
    assert len(accounts) == 2
    assert accounts[0].ctid_trader_account_id == 40123456
    assert accounts[0].is_live is False
    assert accounts[0].trader_login == 1234567
    assert accounts[0].broker_title == "Pepperstone"
    assert accounts[1].is_live is True


def test_parse_accounts_response_raises_on_oa_error() -> None:
    msg = {
        "payloadType": 2142,
        "payload": {"errorCode": "INVALID_REQUEST", "description": "bad token"},
    }
    with pytest.raises(AccountDiscoveryError, match="INVALID_REQUEST"):
        parse_accounts_response(msg)
