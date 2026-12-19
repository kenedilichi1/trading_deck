from datetime import datetime
from itertools import product

import pytest
from pydantic import ValidationError

from desk.shared.domain.primitives import Side
from desk.trading.domain.intent import (
    IllegalTransition,
    IntentStatus,
    client_id_for,
    is_legal_transition,
)
from tests.factories import T0, at, intent

LEGAL = {
    ("pending", "filled"),
    ("pending", "rejected_by_broker"),
    ("pending", "unknown"),
    ("unknown", "filled"),
    ("unknown", "rejected_by_broker"),
    ("filled", "closed"),
}
ALL: tuple[IntentStatus, ...] = ("pending", "filled", "rejected_by_broker", "unknown", "closed")


def test_client_id_is_deterministic() -> None:
    assert client_id_for("acct", "ema", T0, Side.BUY) == "acct:ema:2026-12-01T08:00:00+00:00:buy"


def test_client_id_rejects_naive_time() -> None:
    with pytest.raises(ValueError):
        client_id_for("acct", "ema", datetime(2026, 12, 1, 8), Side.BUY)  # noqa: DTZ001


@pytest.mark.parametrize(("old", "new"), list(product(ALL, ALL)))
def test_only_legal_transitions(old: IntentStatus, new: IntentStatus) -> None:
    assert is_legal_transition(old, new) is ((old, new) in LEGAL)
    if (old, new) in LEGAL:
        moved = intent(status=old).moved_to(new, at=at(1), reason="why")
        assert (moved.status, moved.updated_at, moved.reason) == (new, at(1), "why")
    else:
        with pytest.raises(IllegalTransition):
            intent(status=old).moved_to(new, at=at(1))


def test_moved_to_keeps_position_id_unless_given() -> None:
    filled = intent().moved_to("filled", at=at(1), position_id="P1")
    closed = filled.moved_to("closed", at=at(2))
    assert closed.position_id == "P1"


def test_intent_requires_positive_units_and_stop() -> None:
    with pytest.raises(ValidationError):
        intent(units=0)
    with pytest.raises(ValidationError):
        intent(stop_price=0)
