import pytest

from desk.operations.domain.trade_ledger import classify_exit_reason


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("stop_loss", "stop"),
        ("take_profit", "target"),
        ("zone_target", "target"),
        ("time_stop", "time"),
        ("session_end", "time"),
        ("manual_close", "manual"),
        ("emergency_flatten", "flatten"),
        ("opposite_signal", "strategy_exit"),
        ("atr_trailing", "strategy_exit"),
        ("", "unknown"),
        (None, "unknown"),
    ],
)
def test_classify_exit_reason(text: str | None, expected: str) -> None:
    assert classify_exit_reason(text) == expected
