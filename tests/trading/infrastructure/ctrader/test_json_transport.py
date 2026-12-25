"""Offline unit tests for cTrader JSON-over-SSL transport parsers."""

from datetime import UTC, datetime
from decimal import Decimal

import pytest

from desk.shared.domain.primitives import Side
from desk.trading.infrastructure.ctrader.json_transport import (
    parse_deals,
    parse_positions,
    parse_symbol_spec,
    parse_trader_account,
    parse_unrealised_pnl,
)
from desk.trading.infrastructure.ctrader.transport import TransportRejectedError


def test_parse_trader_account_extracts_balance_and_leverage() -> None:
    msg = {
        "payloadType": 2122,
        "payload": {
            "trader": {
                "ctidTraderAccountId": 50037977,
                "balance": 1_000_000,
                "moneyDigits": 2,
                "leverageInCents": 3000,
            }
        },
    }
    info = parse_trader_account(msg, is_live=False, currency="USD", unrealised_pnl_scaled=0)
    assert info.account_id == 50037977
    assert info.is_live is False
    assert info.balance_scaled == 1_000_000
    assert info.equity_scaled == 1_000_000
    assert info.money_digits == 2
    assert info.currency == "USD"
    assert info.leverage_in_cents == 3000


def test_parse_trader_account_includes_unrealised_pnl_in_equity() -> None:
    msg = {
        "payloadType": 2122,
        "payload": {
            "trader": {
                "ctidTraderAccountId": 50037977,
                "balance": 1_000_000,
                "moneyDigits": 2,
                "leverageInCents": 3000,
            }
        },
    }
    info = parse_trader_account(msg, is_live=False, currency="USD", unrealised_pnl_scaled=-25_000)
    assert info.balance_scaled == 1_000_000
    assert info.equity_scaled == 975_000


def test_parse_symbol_spec() -> None:
    msg = {
        "payloadType": 2117,
        "payload": {
            "symbol": [
                {
                    "symbolId": 1,
                    "digits": 5,
                    "pipPosition": 4,
                    "lotSize": 10_000_000,
                    "minVolume": 100_000,
                    "stepVolume": 100_000,
                }
            ]
        },
    }
    spec = parse_symbol_spec(msg, "EURUSD")
    assert spec.symbol == "EURUSD"
    assert spec.symbol_id == 1
    assert spec.digits == 5
    assert spec.min_volume_cents == 100_000
    assert spec.step_volume_cents == 100_000


def test_parse_positions_extracts_open_positions() -> None:
    msg = {
        "payloadType": 2125,
        "payload": {
            "position": [
                {
                    "positionId": 9001,
                    "tradeData": {
                        "symbolId": 1,
                        "volume": 1_000_000,
                        "tradeSide": 1,
                        "openTimestamp": 1_766_598_000_000,
                        "label": "acct:ema:1",
                    },
                    "price": 1.10010,
                    "stopLoss": 1.09510,
                    "takeProfit": 1.11010,
                }
            ]
        },
    }
    positions = parse_positions(msg, {1: "EURUSD"})
    assert len(positions) == 1
    p = positions[0]
    assert p.position_id == "9001"
    assert p.client_id == "acct:ema:1"
    assert p.symbol == "EURUSD"
    assert p.side is Side.BUY
    assert p.volume_cents == 1_000_000
    assert p.entry_price == Decimal("1.10010")
    assert p.stop_price == Decimal("1.09510")
    assert p.opened_at == datetime.fromtimestamp(1_766_598_000, tz=UTC)


def test_parse_deals_extracts_closed_deals() -> None:
    msg = {
        "payloadType": 2134,
        "payload": {
            "deal": [
                {
                    "dealId": 5001,
                    "positionId": 9001,
                    "symbolId": 1,
                    "tradeSide": 2,
                    "volume": 1_000_000,
                    "executionPrice": 1.10500,
                    "commission": -350,
                    "executionTimestamp": 1_766_601_600_000,
                    "moneyDigits": 2,
                    "label": "acct:ema:1",
                    "closePositionDetail": {
                        "grossProfit": 4900,
                        "swap": -20,
                        "commission": -350,
                        "moneyDigits": 2,
                    },
                }
            ]
        },
    }
    deals = parse_deals(msg, {1: "EURUSD"}, currency="USD")
    assert len(deals) == 1
    d = deals[0]
    assert d.deal_id == "5001"
    assert d.position_id == "9001"
    assert d.side is Side.SELL
    assert d.gross_profit_scaled == 4900
    assert d.swap_scaled == -20
    assert d.commission_scaled == -350
    assert d.currency == "USD"
    assert d.is_close is True


def test_parse_unrealised_pnl_sums_net_values() -> None:
    from desk.trading.infrastructure.ctrader.json_transport import parse_unrealised_pnl

    msg = {
        "payloadType": 2188,
        "payload": {
            "positionUnrealizedPnL": [
                {"positionId": 1, "grossUnrealizedPnL": -1500, "netUnrealizedPnL": -1850},
                {"positionId": 2, "grossUnrealizedPnL": 600, "netUnrealizedPnL": 500},
            ]
        },
    }
    assert parse_unrealised_pnl(msg) == -1350


def test_parse_positions_fails_closed_on_unknown_symbol_id() -> None:
    import pytest

    from desk.trading.infrastructure.ctrader.transport import TransportRejectedError

    msg = {
        "payloadType": 2125,
        "payload": {
            "position": [
                {
                    "positionId": 9001,
                    "tradeData": {"symbolId": 999, "volume": 100_000, "tradeSide": 1},
                    "price": 1.10,
                    "stopLoss": 1.09,
                }
            ]
        },
    }
    with pytest.raises(TransportRejectedError, match="unmapped symbolId 999"):
        parse_positions(msg, {1: "EURUSD"})


def test_check_execution_event_rejects_rejected_and_error_code() -> None:
    import pytest

    from desk.trading.infrastructure.ctrader.json_transport import _check_execution_event
    from desk.trading.infrastructure.ctrader.transport import (
        TransportDuplicateError,
        TransportRejectedError,
    )

    with pytest.raises(TransportRejectedError, match="executionType=7"):
        _check_execution_event({"payload": {"executionType": 7}})
    with pytest.raises(TransportDuplicateError, match="DUPLICATE"):
        _check_execution_event({"payload": {"executionType": 7, "errorCode": "DUPLICATE_ORDER"}})
    _check_execution_event({"payload": {"executionType": 3}})


def test_parse_unrealised_pnl_fails_closed_when_both_fields_missing() -> None:
    msg = {
        "payloadType": 2188,
        "payload": {"positionUnrealizedPnL": [{"positionId": 42}]},
    }
    with pytest.raises(TransportRejectedError, match="missing net and gross PnL"):
        parse_unrealised_pnl(msg)
