"""Load config/research.yaml into a validated ResearchSplit."""

from pathlib import Path
from typing import Final

import yaml
from pydantic import ValidationError

from desk.research.domain.split import ResearchSplit
from desk.shared.infrastructure.paths import REPO_ROOT

DEFAULT_RESEARCH_SPLIT_PATH: Final = REPO_ROOT / "config" / "research.yaml"


class ResearchSplitError(ValueError):
    """config/research.yaml is unreadable or invalid."""


def load_research_split(path: Path = DEFAULT_RESEARCH_SPLIT_PATH) -> ResearchSplit | None:
    """Return the configured ResearchSplit, or None when the file does not exist."""
    if not path.exists():
        return None
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as e:
        raise ResearchSplitError(f"cannot read {path}: {e}") from e
    if not isinstance(raw, dict):
        raise ResearchSplitError(f"{path}: expected a YAML mapping")
    try:
        return ResearchSplit.model_validate(raw)
    except ValidationError as e:
        raise ResearchSplitError(f"{path}: {e}") from e
