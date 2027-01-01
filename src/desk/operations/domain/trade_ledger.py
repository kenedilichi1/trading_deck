"""The trade ledger records: one per round-trip trade, for both desks (pure)."""

from decimal import Decimal
from typing import Final, Literal

from desk.operations.domain.crypto_autopilot import AutopilotDesk
from desk.shared.domain.primitives import Side
from desk.shared.domain.record import Record
from desk.shared.domain.time import UtcDatetime

ExitReason = Literal[
    "target",
    "stop",
    "strategy_exit",
    "time",
    "flatten",
    "manual",
    "liquidation",
    "auto_deleverage",
    "unknown",
]
TradeSource = Literal["spot_paper", "exchange", "journal_estimate", "unpriced"]
R_PLACES: Final = Decimal("0.0001")


class LedgerTrade(Record):
    trade_id: str
    desk: AutopilotDesk
    strategy: str
    symbol: str
    side: Side
    opened_at: UtcDatetime
    closed_at: UtcDatetime
    entry_price: Decimal
    initial_stop: Decimal
    exit_price: Decimal | None
    exit_reason: ExitReason
    qty: Decimal
    take_profit: Decimal | None = None
    fees_usdt: Decimal | None = None
    pnl_usdt: Decimal | None = None
    r_multiple: Decimal | None = None
    mfe_r: Decimal | None = None
    mae_r: Decimal | None = None
    regime: str | None = None
    source: TradeSource
    close_records: int = 1
    warnings: tuple[str, ...] = ()
    # The research fee multiple the trade was admitted under (None = the micro-mode gate).
    research_gate_multiple: Decimal | None = None


class OpenTrade(Record):
    desk: AutopilotDesk
    strategy: str
    symbol: str
    side: Side
    opened_at: UtcDatetime
    entry_price: Decimal
    initial_stop: Decimal
    qty: Decimal


class LedgerBuild(Record):
    trades: tuple[LedgerTrade, ...]
    open_trades: tuple[OpenTrade, ...]
    unresolved: int
    warnings: tuple[str, ...] = ()


_STOP_WORDS: Final = ("stop_loss", "stop_gap")
_TARGET_WORDS: Final = ("target", "take_profit")
_TIME_WORDS: Final = ("time", "session_end")
_FLATTEN_WORDS: Final = ("flatten", "emergency", "kill")


def classify_exit_reason(text: str | None) -> ExitReason:
    """Map a broker or strategy close reason onto the ledger's exit reasons."""
    reason = (text or "").strip().lower()
    if not reason:
        return "unknown"
    if reason == "stop" or any(word in reason for word in _STOP_WORDS):
        return "stop"
    if any(word in reason for word in _TARGET_WORDS):
        return "target"
    if any(word in reason for word in _TIME_WORDS):
        return "time"
    if "manual" in reason:
        return "manual"
    if any(word in reason for word in _FLATTEN_WORDS):
        return "flatten"
    return "strategy_exit"


def classify_exchange_close_text(text: str | None) -> ExitReason | None:
    """Read Gate's `PositionClose.text`. Only a liquidation (`liq-...`), an auto-deleverage
    (`auto_deleveraging`) or a close from the exchange's own web or app (`web`, `app`) says
    anything; `api` is what the desk's own stops and closes carry, so it decides nothing."""
    value = (text or "").strip().lower()
    if value.startswith("liq"):
        return "liquidation"
    if value.startswith(("auto_deleverag", "adl")):
        return "auto_deleverage"
    if value in ("web", "app") or value.startswith(("web-", "app-")):
        return "manual"
    return None
