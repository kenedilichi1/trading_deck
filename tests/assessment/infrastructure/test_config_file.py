from pathlib import Path

import pytest

from desk.assessment.domain.counter_case import COUNTER_CASE_CHECKS
from desk.assessment.infrastructure.config_file import (
    ASSESSMENT_CONFIG_PATH,
    AssessmentConfigError,
    load_assessment_config,
)


def test_loads_repo_assessment_yaml_with_all_checks_disabled_by_default() -> None:
    cfg = load_assessment_config(ASSESSMENT_CONFIG_PATH)
    for name in COUNTER_CASE_CHECKS:
        assert getattr(cfg.counter_case, name).enabled is False
    assert cfg.half_threshold <= cfg.full_threshold


def test_rejects_duplicate_keys_and_invalid_thresholds(tmp_path: Path) -> None:
    dup = tmp_path / "dup.yaml"
    dup.write_text("full_threshold: 0.0\nfull_threshold: 0.5\n", encoding="utf-8")
    with pytest.raises(AssessmentConfigError, match="duplicate key"):
        load_assessment_config(dup)

    bad = tmp_path / "bad.yaml"
    bad.write_text("full_threshold: -0.5\nhalf_threshold: 0.2\n", encoding="utf-8")
    with pytest.raises(AssessmentConfigError):
        load_assessment_config(bad)

    with pytest.raises(AssessmentConfigError):
        load_assessment_config(tmp_path / "missing.yaml")
