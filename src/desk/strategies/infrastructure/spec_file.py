"""Strategy spec files: YAML parsed with the shared strict loader (duplicate keys refused)."""

from collections.abc import Sequence
from pathlib import Path

import yaml

from desk.shared.infrastructure.yaml_file import load_yaml
from desk.strategies.application.ports import SpecFileError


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
