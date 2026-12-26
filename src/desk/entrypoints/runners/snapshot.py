"""The intelligence snapshot's settings as the owner's risk policy sets them."""

from desk.intelligence.domain.macro import SnapshotSettings
from desk.risk.domain.policy import NewsBlackout


def snapshot_settings(blackout: NewsBlackout) -> SnapshotSettings:
    """The policy's news blackout window, with every other setting at its default."""
    return SnapshotSettings(
        blackout_min_impact=blackout.impact,
        blackout_minutes_before=blackout.minutes_before,
        blackout_minutes_after=blackout.minutes_after,
    )
