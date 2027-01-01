from desk.operations.domain.alerting import scrub_alert_text


def test_explicit_secrets_and_token_shapes_are_removed() -> None:
    text = scrub_alert_text(
        "failed with key abc-SECRET-123 and 123456789:AAHdqTcvCH1vGWJxfSeofSAs0K5PALDsaw9 ok",
        ("abc-SECRET-123",),
    )
    assert "abc-SECRET-123" not in text and "AAHdqTcvCH1vGWJxfSeofSAs0K5PALDsaw9" not in text
    assert text.count("[REDACTED]") == 2


def test_long_key_like_strings_are_removed_but_plain_words_stay() -> None:
    key = "a1b2c3d4e5f60718293a4b5c6d7e8f90abcdef12"
    text = scrub_alert_text(f"Spot Paper halted: spot_momentum_breakout_1h.yaml key={key}", ())
    assert key not in text
    assert "spot_momentum_breakout_1h.yaml" in text and "Spot Paper halted" in text


def test_the_message_is_cut_to_a_short_length() -> None:
    assert len(scrub_alert_text("word " * 500, ())) <= 500
