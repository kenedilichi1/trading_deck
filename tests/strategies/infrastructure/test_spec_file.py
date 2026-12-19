from pathlib import Path

import pytest
import yaml

from desk.shared.infrastructure.paths import REPO_ROOT
from desk.strategies.application.ports import SpecFileError
from desk.strategies.domain.blocks.registry import BLOCKS
from desk.strategies.domain.spec import validate_spec
from desk.strategies.infrastructure.spec_file import YamlSpecFiles, load_spec_file
from tests.fake_blocks import FAKE_REGISTRY

BASELINES = REPO_ROOT / "strategies" / "baselines"


def test_loads_a_mapping(tmp_path: Path) -> None:
    path = tmp_path / "s.yaml"
    path.write_text("name: x\npairs: [EURUSD]\n")
    assert load_spec_file(path) == {"name": "x", "pairs": ["EURUSD"]}


def test_missing_file(tmp_path: Path) -> None:
    with pytest.raises(SpecFileError, match=r"cannot read .*nope\.yaml"):
        load_spec_file(tmp_path / "nope.yaml")


def test_invalid_yaml_names_the_line(tmp_path: Path) -> None:
    path = tmp_path / "bad.yaml"
    path.write_text("name: x\npairs: [EURUSD\n")
    with pytest.raises(SpecFileError, match=r"not valid YAML.*line"):
        load_spec_file(path)


def test_duplicate_keys_are_refused(tmp_path: Path) -> None:
    path = tmp_path / "dup.yaml"
    path.write_text("name: x\nname: y\n")
    with pytest.raises(SpecFileError, match="duplicate key 'name'"):
        load_spec_file(path)


def test_not_utf8(tmp_path: Path) -> None:
    path = tmp_path / "latin.yaml"
    path.write_bytes(b"name: caf\xe9\n")
    with pytest.raises(SpecFileError, match="not UTF-8"):
        load_spec_file(path)


def test_find_expands_folders_to_sorted_yaml_files(tmp_path: Path) -> None:
    for name in ("b.yaml", "a.yaml", "notes.md", "c.yml"):
        (tmp_path / name).write_text("x: 1\n")
    single = tmp_path / "elsewhere.yaml"
    files = YamlSpecFiles()
    assert files.find([tmp_path, single]) == [tmp_path / "a.yaml", tmp_path / "b.yaml", single]


def test_unquoted_times_get_a_hint_to_quote_them(tmp_path: Path) -> None:
    # YAML 1.1 reads an unquoted 16:00 as the base-60 integer 960.
    raw = yaml.safe_load((BASELINES / "london_breakout.yaml").read_text())
    raw["exits"][1]["params"]["time"] = "TIME"
    path = tmp_path / "unquoted.yaml"
    path.write_text(yaml.safe_dump(raw, sort_keys=False).replace("time: TIME", "time: 16:00"))
    loaded = load_spec_file(path)
    assert isinstance(loaded, dict)
    assert loaded["exits"][1]["params"]["time"] == 960
    errors = validate_spec(loaded, BLOCKS).errors
    assert len(errors) == 1
    assert errors[0].startswith("exits.1.params.time:")
    assert "quote times, e.g. '16:00'" in errors[0]


def test_every_baseline_validates_against_the_real_catalogue() -> None:
    files = YamlSpecFiles()
    for path in files.find([BASELINES]):
        report = validate_spec(files.load(path), BLOCKS)
        assert report.ok, (path.name, report.errors)


def test_every_baseline_parses_and_validates_against_the_catalogue_names() -> None:
    files = YamlSpecFiles()
    paths = files.find([BASELINES])
    assert len(paths) == 5
    for path in paths:
        report = validate_spec(files.load(path), FAKE_REGISTRY)
        assert report.ok, (path.name, report.errors)
        expected_unmet = ("rate_differential",) if path.stem == "daily_trend_carry" else ()
        assert report.unmet_data == expected_unmet, path.name
