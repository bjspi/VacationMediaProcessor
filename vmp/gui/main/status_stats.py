"""Status bar statistics and header badge counts for the main window (mixin)."""

from __future__ import annotations

from ...core.i18n import tr
from ...core.models import MediaItem, MediaKind
from ...metadata import has_gps
from ...pair_cleanup import find_pairs
from ...reports import lacks_capture_date
from ..common.plan_display import human_size


class StatusStatsMixin:
    """Counts for the overview, the status bar and the badges of the header buttons."""

    def _update_stats(self) -> None:
        """Show the number and the total size of images, videos and all files."""
        self.overview.count(self.plans)
        items = [plan.analysis.item for plan in self.plans]
        images = [item for item in items if item.kind == MediaKind.IMAGE]
        videos = [item for item in items if item.kind == MediaKind.VIDEO]
        self.stats_label.setText(
            tr(
                "Bilder: {img_count} ({img_size})  "
                "|  Videos: {vid_count} ({vid_size})  "
                "|  Gesamt: {total_count} ({total_size})"
            ).format(
                img_count=len(images),
                img_size=self._total_size(images),
                vid_count=len(videos),
                vid_size=self._total_size(videos),
                total_count=len(items),
                total_size=self._total_size(items),
            )
        )

    def _total_size(self, items: list[MediaItem]) -> str:
        """Return the total size, and what it was before if files were processed."""
        current = sum(item.size for item in items)
        original = sum(self._original_sizes.get(item.path, item.size) for item in items)
        return human_size(current) if original == current else f"{human_size(original)} -> {human_size(current)}"

    def _update_badges(self) -> None:
        """Show on the header buttons how many files have no date, a duplicate or no position."""
        self.missing_button.set_count(sum(map(lacks_capture_date, self.results)))
        self.pairs_button.set_count(len(find_pairs(self.results)))
        self.gps_repair_button.set_count(sum(not has_gps(result.metadata.tags) for result in self.results))
        self._stats_timer.start()
