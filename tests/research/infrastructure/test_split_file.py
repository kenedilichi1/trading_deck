from datetime import date
from pathlib import Path

import pytest

from desk.research.infrastructure.split_file import (
    DEFAULT_RESEARCH_SPLIT_PATH,
    ResearchSplitError,
    load_research_split,
)


def test_default_research_split_file_is_valid() -> None:
    split = load_research_split(DEFAULT_RESEARCH_SPLIT_PATH)
    assert split is not None
    assert split.data_start < split.train_start <= split.train_end < split.locked_test_start


def test_missing_file_returns_none(tmp_path: Path) -> None:
    assert load_research_split(tmp_path / "missing.yaml") is None


def test_invalid_dates_raise_research_split_error(tmp_path: Path) -> None:
    bad = tmp_path / "research.yaml"
    bad.write_text(
        "data_start: 2020-01-01\n"
        "train_start: 2019-01-01\n"
        "train_end: 2023-12-31\n"
        "locked_test_start: 2024-01-01\n"
        "locked_test_end: 2025-12-31\n",
        encoding="utf-8",
    )
    with pytest.raises(ResearchSplitError):
        load_research_split(bad)


def test_valid_custom_file_loads(tmp_path: Path) -> None:
    path = tmp_path / "research.yaml"
    path.write_text(
        "data_start: 2018-01-01\n"
        "train_start: 2019-01-01\n"
        "train_end: 2022-12-31\n"
        "locked_test_start: 2023-01-01\n"
        "locked_test_end: 2024-12-31\n",
        encoding="utf-8",
    )
    split = load_research_split(path)
    assert split is not None
    assert split.train_start == date(2019, 1, 1)
    assert split.locked_test_end == date(2024, 12, 31)
