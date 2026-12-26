"""Strategy spec files: YAML parsed with the shared strict loader (duplicate keys refused)."""

import logging
from collections.abc import Sequence
from pathlib import Path
from typing import Literal, NamedTuple

import yaml

from desk.shared.infrastructure.yaml_file import load_yaml
from desk.strategies.application.ports import SpecFileError
from desk.strategies.domain.spec import StrategySpec

_LOG = logging.getLogger(__name__)


def load_spec_file(path: Path) -> object:
    """Parse one spec file. Every failure is a SpecFileError naming the file and the problem."""
    try:
        return load_yaml(path)
    except UnicodeDecodeError as e:
        raise SpecFileError(f"{path}: not UTF-8 text ({e.reason} at byte {e.start})") from e
    except OSError as e:
        raise SpecFileError(f"cannot read {path}: {e.strerror or e}") from e
    except yaml.YAMLError as e:
        raise SpecFileError(f"{path}: not valid YAML: {_describe(e)}") from e


def _describe(error: yaml.YAMLError) -> str:
    if isinstance(error, yaml.MarkedYAMLError):
        what = " ".join(p for p in (error.context, error.problem) if p)
        mark = error.problem_mark or error.context_mark
        if mark is not None:
            return f"{what} (line {mark.line + 1}, column {mark.column + 1})"
        return what
    return str(error)


class YamlSpecFiles:
    """The SpecFiles port on the local filesystem."""

    def find(self, paths: Sequence[Path]) -> list[Path]:
        found: list[Path] = []
        for path in paths:
            found.extend(sorted(path.glob("*.yaml")) if path.is_dir() else [path])
        return found

    def load(self, path: Path) -> object:
        return load_spec_file(path)


class DiscoveredSpec(NamedTuple):
    group: Literal["baseline", "inbox"]
    path: Path
    spec: StrategySpec


def discover_spec_files(strategies_root: Path) -> list[DiscoveredSpec]:
    """Load all valid strategy specs under `baselines/` and `inbox/`, with their files.

    A file that does not load or validate is skipped and named in a warning."""
    found: list[DiscoveredSpec] = []
    folders: tuple[tuple[str, Literal["baseline", "inbox"]], ...] = (
        ("baselines", "baseline"),
        ("inbox", "inbox"),
    )
    for folder_name, group in folders:
        folder = strategies_root / folder_name
        if not folder.is_dir():
            continue
        for path in sorted(folder.glob("*.yaml")):
            try:
                spec = StrategySpec.model_validate(load_spec_file(path))
            except Exception as exc:
                _LOG.warning("skipping invalid strategy spec %s: %s", path, exc)
                continue
            found.append(DiscoveredSpec(group, path, spec))
    return found


def discover_specs(
    strategies_root: Path,
) -> list[tuple[Literal["baseline", "inbox"], StrategySpec]]:
    """Load all valid strategy specs under `baselines/` and `inbox/`."""
    return [(d.group, d.spec) for d in discover_spec_files(strategies_root)]
