"""Re-scan regressions using the group names returned by ExifTool -G1."""

import unittest
from pathlib import Path

from vmp.core.models import (
    ActionKind,
    AppSettings,
    MediaItem,
    MediaKind,
    PlanStatus,
    RawMetadata,
)
from vmp.metadata import analyze_item
from vmp.planner import build_plans


class GroupedMarkerTests(unittest.TestCase):
    def test_readback_comment_groups_prevent_reencoding(self) -> None:
        for kind, suffix, key in (
            (MediaKind.IMAGE, ".jpg", "EXIF:UserComment"),
            (MediaKind.IMAGE, ".jpg", "ExifIFD:UserComment"),
            (MediaKind.IMAGE, ".heic", "ExifIFD:UserComment"),
            (MediaKind.VIDEO, ".mp4", "QuickTime:Comment"),
            (MediaKind.VIDEO, ".mp4", "ItemList:Comment"),
            (MediaKind.VIDEO, ".mov", "UserData:Comment"),
            (MediaKind.VIDEO, ".mp4", "Keys:Comment"),
        ):
            with self.subTest(kind=kind, key=key):
                root = Path.cwd()
                item = MediaItem(root / f"20240712_141516{suffix}", root, kind)
                raw = RawMetadata(
                    str(item.path), {key: "VacationMediaProcessor normalized timestamps; local=2024-07-12 14:15:16"}
                )
                settings = AppSettings()
                result = analyze_item(item, raw, settings.metadata)
                plan = build_plans([result], settings)[0]
                self.assertEqual(result.status, PlanStatus.DONE)
                self.assertEqual(plan.final_path, item.path)
                self.assertEqual([a.kind for a in plan.actions], [ActionKind.METADATA_NORMALIZE])

    def test_unrelated_readback_comment_does_not_mark_done(self) -> None:
        root = Path.cwd()
        item = MediaItem(root / "20240712_141516.mp4", root, MediaKind.VIDEO)
        result = analyze_item(
            item, RawMetadata(str(item.path), {"ItemList:Comment": "Summer trip"}), AppSettings().metadata
        )
        self.assertNotEqual(result.status, PlanStatus.DONE)
