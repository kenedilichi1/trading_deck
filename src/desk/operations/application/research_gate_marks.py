"""Mark ledger trades that were admitted under the research fee multiple.

The runner writes `(research gate Nx)` on the fill row (spot paper: in the reasons; dry run: in
the bull case). A trade matches the row with the same strategy, symbol and opening time. The
marker only labels a trade; the scorecard keeps such trades out of every promotion number."""

import re
from collections.abc import Iterable, Sequence
from datetime import datetime
from decimal import Decimal, InvalidOperation

from desk.operations.application.crypto_executor import CryptoDecisionEntry
from desk.operations.domain.trade_ledger import LedgerTrade

_MARK = re.compile(r"\(research gate ([0-9]+(?:\.[0-9]+)?)x\)")


def research_gate_multiple(entry: CryptoDecisionEntry) -> Decimal | None:
    for text in (*entry.reasons, entry.bull_case):
        found = _MARK.search(text)
        if found is not None:
            try:
                return Decimal(found.group(1))
            except InvalidOperation:
                return None
    return None


def mark_research_gate(
    trades: Sequence[LedgerTrade], rows: Iterable[CryptoDecisionEntry]
) -> tuple[LedgerTrade, ...]:
    marks: dict[tuple[str, str, datetime], Decimal] = {}
    for row in rows:
        if row.outcome not in ("filled", "dry_run"):
            continue
        multiple = research_gate_multiple(row)
        if multiple is not None:
            marks[(row.strategy, row.symbol, row.time)] = multiple
    return tuple(
        t.model_copy(update={"research_gate_multiple": m})
        if (m := marks.get((t.strategy, t.symbol, t.opened_at))) is not None
        else t
        for t in trades
    )
