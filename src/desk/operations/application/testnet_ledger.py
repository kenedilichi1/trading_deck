"""Rebuild the testnet trade ledger from the crypto journal and the exchange's close history.

Spot paper trades come ready-made from the paper broker; testnet trades are rebuilt here from the
opening fills in the crypto decision journal and the exchange's position-close history (pure).

How a trade is found:
- An opening row is a `filled` (or `emergency_closed`) futures row with no management reason.
  Its window runs to the next opening row on the same symbol: the desk holds one position per
  symbol, so a later open proves the earlier position is gone.
- The exchange closes for the same symbol and side that fall in the window (and that were
  opened at about the same time) are combined, oldest first, until they cover the opened
  quantity. Each exchange close belongs to one trade only.
- A `position_closed:` journal row by the same strategy names the exit reason. Without one, an
  exit at (or through) the latest stop is a `stop`; anything else is `unknown`.
- With no exchange data but a journal close row, the trade is estimated from the row.
- With neither, the last open on a symbol is an open trade and an earlier one is `unresolved`.
"""

from collections import defaultdict
from collections.abc import Iterable
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Final

from desk.market_data.domain.instrument import CRYPTO_INSTRUMENTS
from desk.operations.application.crypto_executor import CryptoDecisionEntry
from desk.operations.application.position_ownership import MANAGEMENT_PREFIXES
from desk.operations.domain.trade_ledger import (
    R_PLACES,
    ExitReason,
    LedgerBuild,
    LedgerTrade,
    OpenTrade,
    classify_exit_reason,
)
from desk.trading.domain.position_close import PositionClose

_OPEN_OUTCOMES: Final = ("filled", "emergency_closed")
_CLOSE_PREFIX: Final = "position_closed:"
_STOP_PREFIX: Final = "stop_tightened:"
_OPEN_TOLERANCE: Final = timedelta(minutes=2)
_STOP_BAND: Final = Decimal("0.15")  # an exit within 0.15 R of the stop (or beyond) is the stop
_COVERED: Final = Decimal("0.999")


def _is_futures(entry: CryptoDecisionEntry) -> bool:
    inst = CRYPTO_INSTRUMENTS.get(entry.symbol)
    return inst is not None and inst.market_kind == "crypto_perp"


def _is_management(entry: CryptoDecisionEntry) -> bool:
    return any(r.startswith(MANAGEMENT_PREFIXES) for r in entry.reasons)


def _reason_after(entry: CryptoDecisionEntry, prefix: str) -> str | None:
    for reason in entry.reasons:
        if reason.startswith(prefix):
            return reason[len(prefix) :].strip()
    return None


def _r_multiple(pnl: Decimal, entry: Decimal, stop: Decimal, qty: Decimal) -> Decimal | None:
    risk = abs(entry - stop) * qty
    return (pnl / risk).quantize(R_PLACES) if risk > 0 else None


def _dedupe(entries: Iterable[CryptoDecisionEntry]) -> list[CryptoDecisionEntry]:
    seen: set[str] = set()
    unique: list[CryptoDecisionEntry] = []
    for e in sorted(entries, key=lambda e: e.time):
        key = e.model_dump_json()
        if key not in seen:
            seen.add(key)
            unique.append(e)
    return unique


def _latest_stop(
    opening: CryptoDecisionEntry, rows: list[CryptoDecisionEntry], before: datetime
) -> Decimal:
    stop = opening.stop_loss
    for row in rows:
        if (
            row.time <= before
            and _reason_after(row, _STOP_PREFIX) is not None
            and row.stop_loss > 0
        ):
            stop = row.stop_loss
    return stop


def _matching_closes(
    opening: CryptoDecisionEntry,
    window_end: datetime | None,
    closes: list[PositionClose],
    used: set[int],
) -> list[tuple[int, PositionClose]]:
    """The exchange closes that belong to `opening`, oldest first, until its qty is covered."""
    chosen: list[tuple[int, PositionClose]] = []
    covered = Decimal(0)
    for idx, candidate in enumerate(closes):
        if idx in used or candidate.symbol != opening.symbol or candidate.side is not opening.side:
            continue
        if candidate.closed_at <= opening.time:
            continue
        if window_end is not None and candidate.closed_at >= window_end:
            continue
        if candidate.opened_at is not None and candidate.opened_at < opening.time - _OPEN_TOLERANCE:
            continue
        chosen.append((idx, candidate))
        covered += candidate.qty
        if covered >= opening.qty * _COVERED:
            break
    return chosen


def build_testnet_trades(
    entries: Iterable[CryptoDecisionEntry], closes: Iterable[PositionClose]
) -> LedgerBuild:
    rows = _dedupe(entries)
    exchange = sorted(set(closes), key=lambda c: (c.closed_at, c.symbol))
    openings_by_symbol: dict[str, list[CryptoDecisionEntry]] = defaultdict(list)
    management_by_symbol: dict[str, list[CryptoDecisionEntry]] = defaultdict(list)
    for row in rows:
        if not _is_futures(row):
            continue
        if _is_management(row):
            management_by_symbol[row.symbol].append(row)
        elif row.outcome in _OPEN_OUTCOMES:
            openings_by_symbol[row.symbol].append(row)

    used: set[int] = set()
    trades: list[LedgerTrade] = []
    open_trades: list[OpenTrade] = []
    unresolved = 0
    for symbol, openings in openings_by_symbol.items():
        management = management_by_symbol[symbol]
        for i, opening in enumerate(openings):
            window_end = openings[i + 1].time if i + 1 < len(openings) else None
            matched = _matching_closes(opening, window_end, exchange, used)
            close_row = next(
                (
                    m
                    for m in management
                    if _reason_after(m, _CLOSE_PREFIX) is not None
                    and m.side is opening.side
                    and m.strategy == opening.strategy
                    and m.time > opening.time
                    and (window_end is None or m.time < window_end)
                ),
                None,
            )
            flattened = opening.outcome == "emergency_closed"
            if matched:
                used.update(idx for idx, _ in matched)
                trades.append(
                    _from_exchange(
                        opening, [c for _, c in matched], close_row, management, flattened
                    )
                )
            elif close_row is not None:
                trades.append(_from_journal(opening, close_row))
            elif flattened:
                trades.append(_unpriced_flatten(opening))
            elif window_end is None:
                open_trades.append(
                    OpenTrade(
                        desk="testnet",
                        strategy=opening.strategy,
                        symbol=opening.symbol,
                        side=opening.side,
                        opened_at=opening.time,
                        entry_price=opening.entry_price,
                        initial_stop=opening.stop_loss,
                        qty=opening.qty,
                    )
                )
            else:
                unresolved += 1
    trades.sort(key=lambda t: (t.opened_at, t.symbol))
    open_trades.sort(key=lambda t: (t.opened_at, t.symbol))
    return LedgerBuild(trades=tuple(trades), open_trades=tuple(open_trades), unresolved=unresolved)


def _exit_reason(
    opening: CryptoDecisionEntry,
    close_row: CryptoDecisionEntry | None,
    management: list[CryptoDecisionEntry],
    exit_price: Decimal,
    closed_at: datetime,
    flattened: bool,
) -> ExitReason:
    if flattened:
        return "flatten"
    if close_row is not None:
        return classify_exit_reason(_reason_after(close_row, _CLOSE_PREFIX))
    risk = abs(opening.entry_price - opening.stop_loss)
    stop = _latest_stop(opening, management, closed_at)
    if risk > 0 and opening.side.sign * (exit_price - stop) <= _STOP_BAND * risk:
        return "stop"
    return "unknown"


def _from_exchange(
    opening: CryptoDecisionEntry,
    closes: list[PositionClose],
    close_row: CryptoDecisionEntry | None,
    management: list[CryptoDecisionEntry],
    flattened: bool,
) -> LedgerTrade:
    qty = sum((c.qty for c in closes), Decimal(0))
    entry_price = sum((c.entry_price * c.qty for c in closes), Decimal(0)) / qty
    exit_price = sum((c.exit_price * c.qty for c in closes), Decimal(0)) / qty
    pnl = sum((c.pnl_usdt for c in closes), Decimal(0))
    fees = sum((c.fees_usdt for c in closes), Decimal(0))
    closed_at = max(c.closed_at for c in closes)
    return LedgerTrade(
        trade_id=opening.client_order_id,
        desk="testnet",
        strategy=opening.strategy,
        symbol=opening.symbol,
        side=opening.side,
        opened_at=opening.time,
        closed_at=closed_at,
        entry_price=entry_price,
        initial_stop=opening.stop_loss,
        exit_price=exit_price,
        exit_reason=_exit_reason(opening, close_row, management, exit_price, closed_at, flattened),
        qty=qty,
        fees_usdt=fees,
        pnl_usdt=pnl,
        r_multiple=_r_multiple(pnl, entry_price, opening.stop_loss, qty),
        source="exchange",
        close_records=len(closes),
    )


def _from_journal(opening: CryptoDecisionEntry, close_row: CryptoDecisionEntry) -> LedgerTrade:
    exit_price = close_row.entry_price
    qty = close_row.qty if close_row.qty > 0 else opening.qty
    pnl = opening.side.sign * (exit_price - opening.entry_price) * qty
    return LedgerTrade(
        trade_id=opening.client_order_id,
        desk="testnet",
        strategy=opening.strategy,
        symbol=opening.symbol,
        side=opening.side,
        opened_at=opening.time,
        closed_at=close_row.time,
        entry_price=opening.entry_price,
        initial_stop=opening.stop_loss,
        exit_price=exit_price,
        exit_reason=classify_exit_reason(_reason_after(close_row, _CLOSE_PREFIX)),
        qty=qty,
        fees_usdt=None,
        pnl_usdt=pnl,
        r_multiple=_r_multiple(pnl, opening.entry_price, opening.stop_loss, qty),
        source="journal_estimate",
    )


def _unpriced_flatten(opening: CryptoDecisionEntry) -> LedgerTrade:
    return LedgerTrade(
        trade_id=opening.client_order_id,
        desk="testnet",
        strategy=opening.strategy,
        symbol=opening.symbol,
        side=opening.side,
        opened_at=opening.time,
        closed_at=opening.time,
        entry_price=opening.entry_price,
        initial_stop=opening.stop_loss,
        exit_price=None,
        exit_reason="flatten",
        qty=opening.qty,
        source="unpriced",
    )
