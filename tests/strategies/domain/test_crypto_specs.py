"""Validation and isolation tests for crypto starter strategy specs in strategies/crypto/."""

from pathlib import Path

import pytest

from desk.market_data.domain.instrument import CRYPTO_INSTRUMENTS, INSTRUMENTS
from desk.shared.infrastructure.paths import REPO_ROOT
from desk.strategies.domain.blocks.registry import BLOCKS
from desk.strategies.domain.spec import InvalidSpec, build_strategy, validate_spec
from desk.strategies.infrastructure.spec_file import load_spec_file

CRYPTO_DIR = REPO_ROOT / "strategies" / "crypto"
EXPECTED_SPECS = ("crypto_range_1h", "crypto_trend_4h")


def _crypto_spec_paths() -> list[Path]:
    return sorted(CRYPTO_DIR.glob("*.yaml"))


def test_crypto_starter_specs_exist() -> None:
    found = tuple(path.stem for path in _crypto_spec_paths())
    assert found == EXPECTED_SPECS


@pytest.mark.parametrize("name", EXPECTED_SPECS)
def test_crypto_spec_validates_and_builds_with_crypto_instruments(name: str) -> None:
    path = CRYPTO_DIR / f"{name}.yaml"
    raw = load_spec_file(path)

    report = validate_spec(raw, BLOCKS, instruments=CRYPTO_INSTRUMENTS)
    assert report.ok, (path.name, report.errors)
    assert report.spec is not None
    assert report.spec.name == name
    assert report.unmet_data == ()
    assert 1 <= len(report.spec.tunable) <= 4

    strategy = build_strategy(report.spec, BLOCKS, instruments=CRYPTO_INSTRUMENTS)
    assert strategy.spec is report.spec


@pytest.mark.parametrize("name", EXPECTED_SPECS)
def test_crypto_spec_is_rejected_by_fx_instruments(name: str) -> None:
    path = CRYPTO_DIR / f"{name}.yaml"
    raw = load_spec_file(path)

    fx_report = validate_spec(raw, BLOCKS, instruments=INSTRUMENTS)
    assert not fx_report.ok
    assert any("unknown pair" in err for err in fx_report.errors)

    crypto_report = validate_spec(raw, BLOCKS, instruments=CRYPTO_INSTRUMENTS)
    assert crypto_report.spec is not None
    with pytest.raises(InvalidSpec, match="unknown pair"):
        build_strategy(crypto_report.spec, BLOCKS)
