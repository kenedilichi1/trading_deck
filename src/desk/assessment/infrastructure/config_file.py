"""Strict YAML loader for config/assessment.yaml (non-risk desk assessment settings)."""

from pathlib import Path

import yaml
from pydantic import ValidationError

from desk.assessment.domain.config import AssessmentConfig
from desk.shared.infrastructure.paths import REPO_ROOT
from desk.shared.infrastructure.yaml_file import load_yaml

ASSESSMENT_CONFIG_PATH = REPO_ROOT / "config" / "assessment.yaml"


class AssessmentConfigError(Exception):
    pass


def load_assessment_config(path: Path = ASSESSMENT_CONFIG_PATH) -> AssessmentConfig:
    """Load and strictly validate AssessmentConfig from YAML (duplicate keys are rejected)."""
    try:
        raw = load_yaml(path)
        if raw is None:
            raw = {}
        return AssessmentConfig.model_validate(raw)
    except (OSError, UnicodeDecodeError, yaml.YAMLError, ValidationError) as e:
        raise AssessmentConfigError(f"{path}: {e}") from e
