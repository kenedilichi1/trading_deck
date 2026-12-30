"""Durable atomic JSON persistence for `CryptoRiskBook` loss-limit baselines.

Fail-closed by design: corrupt, truncated, or schema-invalid files raise
`CryptoRiskBookStoreError` instead of silently resetting daily/weekly/drawdown losses.
"""

import json
import os
import tempfile
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from desk.risk.domain.crypto_policy import CryptoOpenPosition, CryptoRiskBook
from desk.shared.domain.money import Money

_REQUIRED_FIELDS = (
    "currency",
    "day_start_equity",
    "week_start_equity",
    "peak_equity",
    "utc_day",
    "utc_week_start",
)


class CryptoRiskBookStoreError(RuntimeError):
    """Raised when persisted crypto risk-book state is corrupt or unreadable."""


@dataclass(frozen=True)
class LoadedRiskBook:
    """Loaded UTC crypto risk book plus persisted exchange-equity anchor offset."""

    book: CryptoRiskBook
    exchange_offset_usdt: Decimal
    virtual_equity_exhausted: bool


def _parse_positive_decimal(raw: Any, field_name: str, path: Path) -> Decimal:
    if isinstance(raw, bool) or not isinstance(raw, (str, int, float)):
        raise CryptoRiskBookStoreError(
            f"Corrupt crypto risk book {path}: {field_name} must be a numeric string/number"
        )
    try:
        value = Decimal(str(raw))
    except (InvalidOperation, ValueError) as exc:
        raise CryptoRiskBookStoreError(
            f"Corrupt crypto risk book {path}: invalid decimal for {field_name}: {raw!r}"
        ) from exc
    if not value.is_finite() or value <= 0:
        raise CryptoRiskBookStoreError(
            f"Corrupt crypto risk book {path}: {field_name} must be finite and positive, "
            f"got {raw!r}"
        )
    return value


def _parse_non_negative_decimal(raw: Any, field_name: str, path: Path) -> Decimal:
    if isinstance(raw, bool) or not isinstance(raw, (str, int, float)):
        raise CryptoRiskBookStoreError(
            f"Corrupt crypto risk book {path}: {field_name} must be a numeric string/number"
        )
    try:
        value = Decimal(str(raw))
    except (InvalidOperation, ValueError) as exc:
        raise CryptoRiskBookStoreError(
            f"Corrupt crypto risk book {path}: invalid decimal for {field_name}: {raw!r}"
        ) from exc
    if not value.is_finite() or value < 0:
        raise CryptoRiskBookStoreError(
            f"Corrupt crypto risk book {path}: {field_name} must be finite and >= 0, got {raw!r}"
        )
    return value


def _parse_iso_date(raw: Any, field_name: str, path: Path) -> date:
    if not isinstance(raw, str):
        raise CryptoRiskBookStoreError(
            f"Corrupt crypto risk book {path}: {field_name} must be an ISO date string"
        )
    try:
        return date.fromisoformat(raw)
    except ValueError as exc:
        raise CryptoRiskBookStoreError(
            f"Corrupt crypto risk book {path}: invalid ISO date for {field_name}: {raw!r}"
        ) from exc


class JsonCryptoRiskBookStore:
    """Atomic JSON store for `CryptoRiskBook` day/week/peak equity baselines."""

    def __init__(self, path: Path) -> None:
        self._path = path

    @property
    def path(self) -> Path:
        return self._path

    def load_and_roll(
        self,
        *,
        equity: Money,
        now: datetime,
        open_positions: tuple[CryptoOpenPosition, ...] = (),
    ) -> CryptoRiskBook:
        loaded = self.load_and_roll_capped(
            exchange_equity=equity,
            now=now,
            open_positions=open_positions,
            capital_cap_usdt=None,
        )
        if loaded.virtual_equity_exhausted:
            raise CryptoRiskBookStoreError(
                f"Crypto virtual equity exhausted in {self._path}: "
                f"equity {equity.amount} <= stored offset {loaded.exchange_offset_usdt}"
            )
        return loaded.book

    def load_and_roll_capped(
        self,
        *,
        exchange_equity: Money,
        now: datetime,
        open_positions: tuple[CryptoOpenPosition, ...] = (),
        capital_cap_usdt: Decimal | None = None,
    ) -> LoadedRiskBook:
        if not exchange_equity.amount.is_finite() or exchange_equity.amount <= 0:
            raise CryptoRiskBookStoreError(
                f"Account equity must be finite and positive, got {exchange_equity.amount}"
            )
        if capital_cap_usdt is not None and (
            not capital_cap_usdt.is_finite() or capital_cap_usdt <= 0
        ):
            raise CryptoRiskBookStoreError(
                f"capital_cap_usdt must be finite and positive, got {capital_cap_usdt}"
            )
        if now.tzinfo is None or now.utcoffset() is None:
            raise CryptoRiskBookStoreError("now must be timezone-aware UTC")

        try:
            raw_text = self._path.read_text(encoding="utf-8")
        except FileNotFoundError:
            if capital_cap_usdt is not None and exchange_equity.amount > capital_cap_usdt:
                offset = exchange_equity.amount - capital_cap_usdt
                virtual_amount = capital_cap_usdt
            else:
                offset = Decimal(0)
                virtual_amount = exchange_equity.amount
            book = CryptoRiskBook.initial(
                Money(amount=virtual_amount, currency=exchange_equity.currency),
                now,
            ).model_copy(update={"open_positions": open_positions})
            return LoadedRiskBook(
                book=book,
                exchange_offset_usdt=offset,
                virtual_equity_exhausted=False,
            )
        except OSError as exc:
            raise CryptoRiskBookStoreError(
                f"Failed to read crypto risk book {self._path}: {exc}"
            ) from exc

        try:
            payload = json.loads(raw_text)
        except json.JSONDecodeError as exc:
            raise CryptoRiskBookStoreError(
                f"Corrupt JSON in crypto risk book {self._path}: {exc}"
            ) from exc

        if not isinstance(payload, dict):
            raise CryptoRiskBookStoreError(
                f"Corrupt crypto risk book {self._path}: root must be a JSON object"
            )

        missing = [k for k in _REQUIRED_FIELDS if k not in payload]
        if missing:
            raise CryptoRiskBookStoreError(
                f"Corrupt crypto risk book {self._path}: missing fields {', '.join(missing)}"
            )

        currency = payload["currency"]
        if not isinstance(currency, str) or currency != exchange_equity.currency:
            raise CryptoRiskBookStoreError(
                f"Crypto risk book currency mismatch in {self._path}: "
                f"stored {currency!r} != current {exchange_equity.currency!r}"
            )

        day_start = _parse_positive_decimal(
            payload["day_start_equity"], "day_start_equity", self._path
        )
        week_start = _parse_positive_decimal(
            payload["week_start_equity"], "week_start_equity", self._path
        )
        peak_equity = _parse_positive_decimal(payload["peak_equity"], "peak_equity", self._path)
        utc_day = _parse_iso_date(payload["utc_day"], "utc_day", self._path)
        utc_week_start = _parse_iso_date(payload["utc_week_start"], "utc_week_start", self._path)

        raw_offset = payload.get("exchange_offset_usdt", "0")
        exchange_offset = _parse_non_negative_decimal(
            raw_offset, "exchange_offset_usdt", self._path
        )

        virtual_amount = exchange_equity.amount - exchange_offset
        exhausted = virtual_amount <= Decimal(0)
        virtual_money = Money(amount=virtual_amount, currency=exchange_equity.currency)

        try:
            stored = CryptoRiskBook(
                equity=virtual_money,
                day_start_equity=day_start,
                week_start_equity=week_start,
                peak_equity=peak_equity,
                utc_day=utc_day,
                utc_week_start=utc_week_start,
                open_positions=(),
            )
            rolled = stored if exhausted else stored.roll_utc(now, virtual_amount)
        except ValueError as exc:
            raise CryptoRiskBookStoreError(
                f"Invalid crypto risk book state in {self._path}: {exc}"
            ) from exc

        return LoadedRiskBook(
            book=rolled.model_copy(update={"open_positions": open_positions}),
            exchange_offset_usdt=exchange_offset,
            virtual_equity_exhausted=exhausted,
        )

    def save(
        self,
        book: CryptoRiskBook,
        *,
        exchange_offset_usdt: Decimal = Decimal(0),
    ) -> None:
        if not exchange_offset_usdt.is_finite() or exchange_offset_usdt < 0:
            raise CryptoRiskBookStoreError(
                f"exchange_offset_usdt must be finite and >= 0, got {exchange_offset_usdt}"
            )
        self._path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "currency": book.equity.currency,
            "day_start_equity": str(book.day_start_equity),
            "exchange_offset_usdt": str(exchange_offset_usdt),
            "week_start_equity": str(book.week_start_equity),
            "peak_equity": str(book.peak_equity),
            "utc_day": book.utc_day.isoformat(),
            "utc_week_start": book.utc_week_start.isoformat(),
        }
        serialized = json.dumps(payload, indent=2, sort_keys=True) + "\n"
        tmp_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=self._path.parent,
                prefix=f".{self._path.name}.",
                suffix=".tmp",
                delete=False,
            ) as fh:
                tmp_path = Path(fh.name)
                fh.write(serialized)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp_path, self._path)
            tmp_path = None
        except OSError as exc:
            raise CryptoRiskBookStoreError(
                f"Failed to persist crypto risk book {self._path}: {exc}"
            ) from exc
        finally:
            if tmp_path is not None:
                tmp_path.unlink(missing_ok=True)
