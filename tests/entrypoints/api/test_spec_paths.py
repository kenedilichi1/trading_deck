"""A spec path from the browser must resolve to a file inside strategies/."""

from pathlib import Path

import pytest

from desk.entrypoints.api.spec_paths import SpecPathError, resolve_inside


@pytest.fixture
def tree(tmp_path: Path) -> Path:
    root = tmp_path / "strategies"
    (root / "inbox").mkdir(parents=True)
    (root / "baselines").mkdir()
    (root / "inbox" / "mine.yaml").write_text("name: mine\n")
    (tmp_path / "secret.yaml").write_text("name: secret\n")
    (tmp_path / "elsewhere").mkdir()
    (tmp_path / "elsewhere" / "other.yaml").write_text("name: other\n")
    return root


def test_a_path_relative_to_the_repository_or_absolute_resolves(tree: Path) -> None:
    mine = (tree / "inbox" / "mine.yaml").resolve()
    assert resolve_inside(tree, "strategies/inbox/mine.yaml") == mine
    assert resolve_inside(tree, str(tree / "inbox" / "mine.yaml")) == mine


def test_a_folder_inside_is_allowed_when_folders_are(tree: Path) -> None:
    assert resolve_inside(tree, "strategies/inbox", folders=True) == (tree / "inbox").resolve()
    with pytest.raises(SpecPathError, match="spec file"):
        resolve_inside(tree, "strategies/inbox")


@pytest.mark.parametrize(
    "raw",
    [
        "strategies/../secret.yaml",
        "strategies/inbox/../../secret.yaml",
        "../secret.yaml",
        "strategies/inbox/../baselines",
    ],
)
def test_traversal_is_rejected_even_when_it_would_land_inside(tree: Path, raw: str) -> None:
    with pytest.raises(SpecPathError, match=r"'\.\.'"):
        resolve_inside(tree, raw, folders=True)


def test_an_absolute_path_outside_is_rejected(tree: Path) -> None:
    with pytest.raises(SpecPathError, match="inside strategies"):
        resolve_inside(tree, str(tree.parent / "secret.yaml"))
    with pytest.raises(SpecPathError, match="inside strategies"):
        resolve_inside(tree, "/etc/passwd")


def test_a_symlinked_file_pointing_out_is_rejected(tree: Path) -> None:
    (tree / "inbox" / "link.yaml").symlink_to(tree.parent / "secret.yaml")
    with pytest.raises(SpecPathError, match="inside strategies"):
        resolve_inside(tree, "strategies/inbox/link.yaml")


def test_a_symlinked_folder_pointing_out_is_rejected(tree: Path) -> None:
    (tree / "inbox" / "dir").symlink_to(tree.parent / "elsewhere", target_is_directory=True)
    with pytest.raises(SpecPathError, match="inside strategies"):
        resolve_inside(tree, "strategies/inbox/dir/other.yaml")
    with pytest.raises(SpecPathError, match="inside strategies"):
        resolve_inside(tree, "strategies/inbox/dir", folders=True)


def test_a_symlink_that_stays_inside_is_fine(tree: Path) -> None:
    (tree / "baselines" / "alias.yaml").symlink_to(tree / "inbox" / "mine.yaml")
    assert (
        resolve_inside(tree, "strategies/baselines/alias.yaml")
        == (tree / "inbox" / "mine.yaml").resolve()
    )


@pytest.mark.parametrize("raw", ["", "   ", "strategies/inbox/missing.yaml", "bad\x00.yaml"])
def test_empty_missing_and_odd_paths_are_rejected(tree: Path, raw: str) -> None:
    with pytest.raises(SpecPathError):
        resolve_inside(tree, raw)


def test_only_yaml_files_are_specs(tree: Path) -> None:
    (tree / "inbox" / "notes.txt").write_text("hi")
    with pytest.raises(SpecPathError, match="yaml"):
        resolve_inside(tree, "strategies/inbox/notes.txt")
