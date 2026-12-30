"""Deposits vs Time-Weighted Return (TWR) ledger for crypto equity tracking."""

import logging
from collections.abc import Sequence
from decimal import Decimal
from pathlib import Path
from typing import Literal

from pydantic import Field

from desk.shared.domain.record import Record
from desk.shared.domain.time import UtcDatetime

_log = logging.getLogger(__name__)
_PCT_QUANT = Decimal("0.01")
_PCT_MULTIPLIER = Decimal("100")


class CryptoDepositEntry(Record):
    time: UtcDatetime
    kind: Literal["deposit", "withdrawal"] = "deposit"
    amount_usdt: Decimal = Field(gt=0, allow_inf_nan=False)
    ngn_amount: Decimal | None = Field(default=None, gt=0, allow_inf_nan=False)
    effective_ngn_rate: Decimal | None = Field(default=None, gt=0, allow_inf_nan=False)
    equity_before_usdt: Decimal = Field(ge=0, allow_inf_nan=False)
    note: str = ""


class CryptoReturnSummary(Record):
    initial_equity_usdt: Decimal
    current_equity_usdt: Decimal
    total_deposited_usdt: Decimal
    total_withdrawn_usdt: Decimal
    net_deposits_usdt: Decimal
    trading_pnl_usdt: Decimal
    twr_pct: Decimal
    avg_ngn_rate: Decimal | None


def compute_twr(
    *,
    initial_equity_usdt: Decimal,
    current_equity_usdt: Decimal,
    cashflows: Sequence[CryptoDepositEntry],
) -> CryptoReturnSummary:
    """Compute exact Time-Weighted Return (TWR) unaffected by deposits or withdrawals."""
    if not initial_equity_usdt.is_finite() or initial_equity_usdt < Decimal(0):
        raise ValueError(f"initial_equity_usdt must be finite and >= 0, got {initial_equity_usdt}")
    if not current_equity_usdt.is_finite() or current_equity_usdt < Decimal(0):
        raise ValueError(f"current_equity_usdt must be finite and >= 0, got {current_equity_usdt}")

    sorted_flows = sorted(cashflows, key=lambda c: c.time)

    total_deposited = sum(
        (c.amount_usdt for c in sorted_flows if c.kind == "deposit"),
        Decimal(0),
    )
    total_withdrawn = sum(
        (c.amount_usdt for c in sorted_flows if c.kind == "withdrawal"),
        Decimal(0),
    )
    net_deposits = total_deposited - total_withdrawn
    trading_pnl = current_equity_usdt - initial_equity_usdt - net_deposits

    growth = Decimal(1)
    prev_equity_after = initial_equity_usdt
    for cf in sorted_flows:
        if prev_equity_after > Decimal(0):
            growth *= cf.equity_before_usdt / prev_equity_after
        signed_cf = cf.amount_usdt if cf.kind == "deposit" else -cf.amount_usdt
        prev_equity_after = max(Decimal(0), cf.equity_before_usdt + signed_cf)

    if prev_equity_after > Decimal(0):
        growth *= current_equity_usdt / prev_equity_after

    twr_pct = ((growth - Decimal(1)) * _PCT_MULTIPLIER).quantize(_PCT_QUANT)

    ngn_deposits = [c for c in sorted_flows if c.kind == "deposit" and c.ngn_amount is not None]
    avg_ngn_rate: Decimal | None = None
    if ngn_deposits:
        total_ngn = sum(
            (c.ngn_amount for c in ngn_deposits if c.ngn_amount is not None), Decimal(0)
        )
        total_usdt_ngn = sum((c.amount_usdt for c in ngn_deposits), Decimal(0))
        if total_usdt_ngn > Decimal(0):
            avg_ngn_rate = (total_ngn / total_usdt_ngn).quantize(_PCT_QUANT)

    return CryptoReturnSummary(
        initial_equity_usdt=initial_equity_usdt,
        current_equity_usdt=current_equity_usdt,
        total_deposited_usdt=total_deposited,
        total_withdrawn_usdt=total_withdrawn,
        net_deposits_usdt=net_deposits,
        trading_pnl_usdt=trading_pnl,
        twr_pct=twr_pct,
        avg_ngn_rate=avg_ngn_rate,
    )


class JsonlCryptoDepositsLedger:
    """Append-only JSONL ledger for crypto deposits and withdrawals."""

    def __init__(self, path: Path) -> None:
        self._path = path

    @property
    def path(self) -> Path:
        return self._path

    def record(self, entry: CryptoDepositEntry) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with self._path.open("a", encoding="utf-8") as fh:
            fh.write(entry.model_dump_json() + "\n")

    def read_all(self) -> tuple[CryptoDepositEntry, ...]:
        """Return all valid deposit/withdrawal entries newest-first, skipping corrupt lines."""
        if not self._path.is_file():
            return ()
        raw_lines = self._path.read_text(encoding="utf-8", errors="replace").splitlines()
        entries: list[CryptoDepositEntry] = []
        for idx, line in enumerate(reversed(raw_lines), start=1):
            stripped = line.strip()
            if not stripped:
                continue
            try:
                entries.append(CryptoDepositEntry.model_validate_json(stripped))
            except ValueError as exc:
                _log.warning(
                    "skipping corrupt crypto deposits line (-%d) in %s: %s",
                    idx,
                    self._path,
                    exc,
                )
        return tuple(entries)
