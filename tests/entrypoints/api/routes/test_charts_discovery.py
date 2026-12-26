"""The chart's strategy picker: which specs it lists, and what it says about the ones it skips."""

import logging
import shutil
from pathlib import Path

import pytest

from desk.entrypoints.api.routes.charts import discover_strategy_options

REPO_STRATEGIES = Path(__file__).resolve().parents[4] / "strategies"


def _root_with(tmp_path: Path, broken: str) -> Path:
    baselines = tmp_path / "baselines"
    baselines.mkdir()
    good = sorted((REPO_STRATEGIES / "baselines").glob("*.yaml"))[0]
    shutil.copy(good, baselines / good.name)
    (baselines / broken).write_text("entry: [unclosed\n", encoding="utf-8")
    return tmp_path


def test_a_broken_spec_is_skipped_and_named_in_a_warning(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    root = _root_with(tmp_path, "broken.yaml")
    with caplog.at_level(logging.WARNING):
        found = discover_strategy_options(root)
    assert len(found) == 1
    assert found[0][0].name == found[0][1].name
    assert any("broken.yaml" in record.getMessage() for record in caplog.records)


def test_a_listed_strategy_carries_its_group_and_file(tmp_path: Path) -> None:
    root = _root_with(tmp_path, "broken.yaml")
    (option, spec), *_ = discover_strategy_options(root)
    assert option.group == "baseline"
    assert option.name == spec.name
    assert option.summary.startswith("Entry: ")
