from collections.abc import Sequence
from pathlib import Path
from typing import Any

from desk.strategies.application.ports import SpecFileError
from desk.strategies.application.validate_inbox import NO_BASELINE, validate_files
from tests.fake_blocks import FAKE_REGISTRY
from tests.strategies.domain.test_spec import valid_raw

INBOX = Path("inbox")
BASELINES = Path("baselines")


class FakeSpecFiles:
    """In-memory spec files: path -> parsed content, or a SpecFileError to raise."""

    def __init__(self, files: dict[Path, object]) -> None:
        self.files = files

    def find(self, paths: Sequence[Path]) -> list[Path]:
        out: list[Path] = []
        for path in paths:
            children = sorted(p for p in self.files if p.parent == path)
            out.extend(children or [path])
        return out

    def load(self, path: Path) -> object:
        if path not in self.files:
            raise SpecFileError(f"cannot read {path}: no such file")
        content = self.files[path]
        if isinstance(content, SpecFileError):
            raise content
        return content


def spec(name: str, timeframe: str = "H4", pairs: tuple[str, ...] = ("EURUSD",)) -> dict[str, Any]:
    raw = valid_raw()
    raw.update(name=name, timeframe=timeframe, pairs=list(pairs))
    return raw


def baselines() -> dict[Path, object]:
    return {
        BASELINES / "ema.yaml": spec("ema_crossover", "H4"),
        BASELINES / "turtle.yaml": spec("turtle_breakout", "D1"),
        BASELINES / "carry.yaml": spec("daily_trend_carry", "D1"),
        BASELINES / "broken.yaml": SpecFileError("not valid YAML"),
    }


def test_reports_one_entry_per_file_with_the_baseline_to_beat() -> None:
    files = FakeSpecFiles(
        {
            INBOX / "a.yaml": spec("a", "H4"),
            INBOX / "b.yaml": spec("b", "M15"),
            INBOX / "c.yaml": spec("c", "D1", ("EURUSD", "GBPUSD")),
            **baselines(),
        }
    )
    reports = validate_files([INBOX], files, FAKE_REGISTRY, BASELINES)
    assert [r.path for r in reports] == [INBOX / "a.yaml", INBOX / "b.yaml", INBOX / "c.yaml"]
    assert all(r.ok for r in reports)
    assert reports[0].baselines == {"EURUSD": ("ema_crossover",)}
    assert reports[1].baselines == {"EURUSD": ()}
    assert reports[2].baselines == {
        "EURUSD": ("daily_trend_carry", "turtle_breakout"),
        "GBPUSD": (),
    }
    assert reports[0].baseline_lines() == ["EURUSD H4: ema_crossover"]
    assert reports[1].baseline_lines() == [f"EURUSD M15: {NO_BASELINE}"]
    assert NO_BASELINE == "none on this timeframe"


def test_a_baseline_is_not_its_own_baseline() -> None:
    files = FakeSpecFiles(baselines())
    reports = validate_files([BASELINES / "ema.yaml"], files, FAKE_REGISTRY, BASELINES)
    assert reports[0].baselines == {"EURUSD": ()}


def test_unreadable_and_invalid_files_are_reported_not_raised() -> None:
    bad = spec("bad")
    bad["entry"]["block"] = "moon_phase"
    bad["missing_blocks"] = ["moon_phase: lunar cycle entry"]
    files = FakeSpecFiles(
        {
            INBOX / "broken.yaml": SpecFileError("broken.yaml: not valid YAML (line 2)"),
            INBOX / "bad.yaml": bad,
            **baselines(),
        }
    )
    reports = validate_files([INBOX, INBOX / "gone.yaml"], files, FAKE_REGISTRY, BASELINES)
    by_name = {r.path.name: r for r in reports}
    assert by_name["broken.yaml"].errors == ("broken.yaml: not valid YAML (line 2)",)
    assert by_name["gone.yaml"].errors == ("cannot read inbox/gone.yaml: no such file",)
    assert by_name["bad.yaml"].errors == ("entry: unknown block 'moon_phase'",)
    assert by_name["bad.yaml"].missing_blocks == ("moon_phase: lunar cycle entry",)
    assert by_name["bad.yaml"].baselines == {}
    assert not any(r.ok for r in reports)


def test_warnings_and_unmet_data_are_carried() -> None:
    carry = spec("carry_like", "D1")
    carry["filters"] = [{"block": "carry_filter", "params": {}}]
    files = FakeSpecFiles({INBOX / "carry.yaml": carry, **baselines()})
    (report,) = validate_files([INBOX], files, FAKE_REGISTRY, BASELINES)
    assert report.ok
    assert report.unmet_data == ("rate_differential",)
    assert len(report.warnings) == 1
