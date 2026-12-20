"""Spec paths that come from the browser. A path must resolve, symlinks followed, to a file (or,
for validation, a folder) inside strategies/, and may not use `..` at all."""

from pathlib import Path


class SpecPathError(ValueError):
    pass


def resolve_inside(root: Path, raw: str, *, folders: bool = False) -> Path:
    """The real path of `raw`: absolute, or relative to the folder holding `root` (so
    `strategies/inbox/x.yaml`). Raises SpecPathError unless it names an existing .yaml file
    (or, with `folders`, a folder) whose real location is inside `root`."""
    if not raw.strip() or "\x00" in raw:
        raise SpecPathError("give the path of a spec file under strategies/")
    path = Path(raw)
    if ".." in path.parts:
        raise SpecPathError("a path with '..' is not allowed")
    candidate = path if path.is_absolute() else root.parent / path
    try:
        resolved = candidate.resolve(strict=True)
    except (OSError, RuntimeError) as e:
        raise SpecPathError(f"no such file: {raw}") from e
    if not resolved.is_relative_to(root.resolve()):
        raise SpecPathError(f"{raw} is not inside strategies/")
    if resolved.is_dir():
        if folders:
            return resolved
        raise SpecPathError(f"{raw} is a folder; a spec file (.yaml) is needed")
    if resolved.suffix not in (".yaml", ".yml"):
        raise SpecPathError(f"{raw} is not a spec file: a .yaml file is needed")
    return resolved
