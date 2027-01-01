"""One owner per open position: who opened it, and what everyone else must do (pure)."""

from collections.abc import Iterable, Mapping
from decimal import Decimal

from desk.operations.application.crypto_executor import CryptoDecisionEntry, CryptoDecisionOutcome
from desk.risk.domain.crypto_policy import CryptoOpenPosition
from desk.shared.domain.primitives import Side
from desk.trading.application.crypto_ports import CryptoOpenPosition as BrokerOpenPosition

MANAGEMENT_PREFIXES = (
    "position_closed:",
    "dry_run_close:",
    "stop_tightened:",
    "dry_run_stop_tightened:",
)


def latest_opening_entry(
    entries: Iterable[CryptoDecisionEntry],
    *,
    symbol: str,
    outcomes: tuple[CryptoDecisionOutcome, ...],
) -> CryptoDecisionEntry | None:
    """The newest journal entry that opened a position on `symbol`: an entry with one of
    `outcomes` and no management reason (a close or a stop change). The journal lists newest
    first, so on equal times the first entry listed wins."""
    latest: CryptoDecisionEntry | None = None
    for entry in entries:
        if (
            entry.symbol == symbol
            and entry.outcome in outcomes
            and not any(r.startswith(MANAGEMENT_PREFIXES) for r in entry.reasons)
            and (latest is None or entry.time > latest.time)
        ):
            latest = entry
    return latest


def position_owner_entry(
    entries: Iterable[CryptoDecisionEntry],
    *,
    symbol: str,
    side: Side,
    outcomes: tuple[CryptoDecisionOutcome, ...],
) -> CryptoDecisionEntry | None:
    """The opening entry of the open `side` position on `symbol`, or None when the newest
    opening fill went the other way (so the open position was not opened by the desk)."""
    latest = latest_opening_entry(entries, symbol=symbol, outcomes=outcomes)
    return latest if latest is not None and latest.side is side else None


def ownership_skip_reason(owner: str | None, strategy: str) -> str | None:
    """Why `strategy` must leave an open position alone, or None when it owns it."""
    if not owner:
        return "position_owner_unknown"
    if owner != strategy:
        return f"position_held_by:{owner}"
    return None


def has_loss_side_stop(side: Side, avg_price: Decimal, stop_loss: Decimal | None) -> bool:
    """True when the position has a positive stop on its losing side of the entry price."""
    return (
        stop_loss is not None
        and stop_loss > 0
        and avg_price > 0
        and side.sign * (avg_price - stop_loss) > 0
    )


def positions_missing_stop(positions: Iterable[BrokerOpenPosition]) -> tuple[str, ...]:
    """The symbols of the open positions with no stop on their losing side (each once, in
    order). Covers every position on the account, whichever lane or owner it belongs to."""
    missing: dict[str, None] = {}
    for p in positions:
        if not has_loss_side_stop(p.side, p.avg_price, p.stop_loss):
            missing[p.symbol] = None
    return tuple(missing)


def strategy_open_risk(
    positions: Iterable[CryptoOpenPosition],
    owners: Mapping[str, str | None],
    strategy: str,
) -> Decimal:
    """The combined open risk (in the account currency) of the positions `strategy` owns.
    `owners` maps a symbol to the strategy that opened its position; a position with an
    unknown owner counts for nobody (the desk-wide limits still count it)."""
    return sum((p.risk_amount for p in positions if owners.get(p.symbol) == strategy), Decimal(0))
