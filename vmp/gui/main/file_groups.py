"""Groups of files that the overview counts and the table can be reduced to."""

from __future__ import annotations

from enum import StrEnum

from ...core.models import MediaKind, MediaPlan, PlanStatus
from ...metadata import has_gps
from ..common.plan_display import is_waiting


class FileGroup(StrEnum):
    """What a card of the overview stands for; a file can be in several groups."""

    ALL = "all"
    IMAGES = "images"
    VIDEOS = "videos"
    READY = "ready"
    REVIEW = "review"
    DONE = "done"
    WITHOUT_GPS = "without_gps"


_GROUP_BY_STATUS = {
    PlanStatus.OK: FileGroup.READY,
    PlanStatus.WARN: FileGroup.REVIEW,
    PlanStatus.SKIP: FileGroup.REVIEW,
    PlanStatus.DONE: FileGroup.DONE,
}


def groups_of(plan: MediaPlan) -> set[FileGroup]:
    """Return all groups a file belongs to."""
    result = plan.analysis
    groups = {FileGroup.ALL, FileGroup.IMAGES if result.item.kind == MediaKind.IMAGE else FileGroup.VIDEOS}
    if is_waiting(plan):
        return groups
    groups.add(_GROUP_BY_STATUS[result.status])
    if not has_gps(result.metadata.tags):
        groups.add(FileGroup.WITHOUT_GPS)
    return groups
