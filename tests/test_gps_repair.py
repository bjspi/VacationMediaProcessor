"""Tests for missing-GPS suggestion and standalone write behavior."""

from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from tests.acceptance.positions import deviations, mistakes
from tests.qt_app import qt_application
from vmp.core.models import (
    Confidence,
    GpsRepairSettings,
    MediaItem,
    MediaKind,
    MetadataSettings,
    PlanStatus,
    RawMetadata,
)
from vmp.core.processes import ProcessResult
from vmp.core.settings import settings_from_payload
from vmp.gps.positions import Position, distance_km, normalize_position
from vmp.gps.records import (
    GpsAssignment,
    GpsRepairEntryResult,
    GpsRepairRecord,
    GpsRepairReport,
    GpsSuggestionMethod,
    GpsSuggestionStatus,
    record_from_result,
)
from vmp.gps.suggestions import build_gps_suggestions
from vmp.gui.common.theme import apply_design, stylesheet
from vmp.gui.gps.dialog import GpsRepairDialog
from vmp.gui.gps.review import GpsReview
from vmp.gui.gps.surroundings import neighbours
from vmp.metadata import analyze_item, gps_coordinates
from vmp.pipeline.gps_repair import apply_gps_assignments, gps_write_arguments

BASE = datetime(2026, 7, 1, 12, 0, 0)


UPDATED_STDOUT = "    1 image files updated\n"
REFUSED_STDOUT = "    0 image files updated\n    1 image files unchanged\n"


def exiftool_result(stdout: str = UPDATED_STDOUT) -> ProcessResult:
    """Build the ExifTool process result the writer inspects."""
    return ProcessResult(args=[], returncode=0, stdout=stdout, stderr="")


def record(
    name: str,
    minutes: int,
    *,
    position: tuple[float, float] | None = None,
    make: str = "Apple",
    model: str = "iPhone 17",
    confidence: Confidence = Confidence.HIGH,
) -> GpsRepairRecord:
    root = Path("C:/trip")
    return GpsRepairRecord(
        path=root / name,
        root=root,
        kind=MediaKind.IMAGE,
        local_dt=BASE + timedelta(minutes=minutes),
        confidence=confidence,
        date_only=False,
        position=Position(*position) if position else None,
        make=make,
        model=model,
    )


class GpsSuggestionTests(unittest.TestCase):
    def test_same_device_bracket_is_safe_and_time_weighted(self) -> None:
        before = record("before.jpg", 0, position=(52.0, 13.0))
        target = record("target.jpg", 5)
        after = record("after.jpg", 20, position=(52.0, 13.02))

        suggestion = build_gps_suggestions([before, target, after], GpsRepairSettings())[0]

        self.assertEqual(suggestion.status, GpsSuggestionStatus.SAFE)
        self.assertEqual(suggestion.method, GpsSuggestionMethod.INTERPOLATED)
        self.assertAlmostEqual(suggestion.position.longitude, 13.005, places=4)

    def test_cross_device_pair_requires_review_without_cluster(self) -> None:
        target = record("camera.jpg", 5, make="Canon", model="R6")
        anchors = [
            record("a.jpg", 0, position=(52.0, 13.0)),
            record("b.jpg", 10, position=(52.0, 13.005)),
        ]
        suggestion = build_gps_suggestions([*anchors, target], GpsRepairSettings())[0]
        self.assertEqual(suggestion.status, GpsSuggestionStatus.REVIEW)

    def test_stationary_cluster_promotes_cross_device_but_keeps_interpolation(self) -> None:
        target = record("camera.jpg", 15, make="Canon", model="R6")
        anchors = [
            record("a.jpg", 0, position=(52.0, 13.000)),
            record("b.jpg", 10, position=(52.0, 13.001)),
            record("c.jpg", 20, position=(52.0, 13.002)),
        ]
        suggestion = build_gps_suggestions([*anchors, target], GpsRepairSettings())[0]
        self.assertEqual(suggestion.status, GpsSuggestionStatus.SAFE)
        self.assertEqual(suggestion.method, GpsSuggestionMethod.CLUSTER_SUPPORTED)
        self.assertAlmostEqual(suggestion.position.longitude, 13.0015, places=5)

    def test_single_same_device_anchor_is_safe_only_inside_two_minutes(self) -> None:
        anchor = record("a.jpg", 0, position=(52.0, 13.0))
        safe = build_gps_suggestions([anchor, record("safe.jpg", 2)], GpsRepairSettings())[0]
        review = build_gps_suggestions([anchor, record("review.jpg", 3)], GpsRepairSettings())[0]
        self.assertEqual(safe.status, GpsSuggestionStatus.SAFE)
        self.assertEqual(review.status, GpsSuggestionStatus.REVIEW)

    def test_close_anchor_helps_although_the_next_one_is_hours_away(self) -> None:
        anchors = [record("a.jpg", 0, position=(52.0, 13.0)), record("b.jpg", 600, position=(48.0, 11.0))]
        suggestion = build_gps_suggestions([*anchors, record("target.jpg", 1)], GpsRepairSettings())[0]
        self.assertEqual(suggestion.status, GpsSuggestionStatus.SAFE)
        self.assertEqual(suggestion.position, (52.0, 13.0))

    def test_a_later_picture_does_not_cast_doubt_on_a_very_close_one(self) -> None:
        """More evidence must never lead to a worse rating."""
        close = record("a.jpg", 0, position=(43.7696, 11.2558))
        target = record("target.jpg", 1)
        alone = build_gps_suggestions([close, target], GpsRepairSettings())[0]
        for minutes in (10, 35, 200, 600):
            with self.subTest(minutes=minutes):
                later = record("b.jpg", minutes, position=(43.7723, 11.2669))
                suggestion = build_gps_suggestions([close, target, later], GpsRepairSettings())[0]
                self.assertEqual((alone.status, suggestion.status), (GpsSuggestionStatus.SAFE,) * 2)
                self.assertLess(distance_km(suggestion.position, close.position), 0.1)

    def test_seconds_matter_while_somebody_is_driving(self) -> None:
        start, end = (
            record("a.jpg", 0, position=(47.0, 8.0)),
            record("b.jpg", 20, position=(47.0, 8.4)),
        )
        suggestion = build_gps_suggestions([start, record("target.jpg", 1), end], GpsRepairSettings())[0]
        self.assertEqual(suggestion.status, GpsSuggestionStatus.REVIEW)
        self.assertEqual(suggestion.method, GpsSuggestionMethod.INTERPOLATED)

    def test_every_suggestion_says_why_and_a_review_says_what_is_in_doubt(self) -> None:
        anchor = record("a.jpg", 0, position=(52.0, 13.0))
        far = record("b.jpg", 100, position=(52.3, 13.0))
        date_only = record("day.jpg", 1)
        date_only.date_only = True
        cases = (
            [anchor, record("t.jpg", 1)],
            [anchor, record("t.jpg", 15)],
            [anchor, record("t.jpg", 50), far],
            [anchor, record("t.jpg", 1, make="Canon", model="R6")],
            [anchor, date_only],
            [record("t.jpg", 1)],
        )
        for records in cases:
            suggestion = build_gps_suggestions(records, GpsRepairSettings())[0]
            with self.subTest(suggestion.summary):
                self.assertTrue(suggestion.reason)
                self.assertEqual(bool(suggestion.doubts), suggestion.status == GpsSuggestionStatus.REVIEW)

    def test_pictures_and_videos_of_a_samsung_phone_come_from_one_device(self) -> None:
        def device(kind: MediaKind, tags: dict[str, str]) -> str:
            item = MediaItem(Path("C:/trip/a"), Path("C:/trip"), kind)
            return record_from_result(analyze_item(item, RawMetadata("a", tags), MetadataSettings())).device_key

        for author, model in (("Galaxy S23", "Galaxy S23"), ("Samsung SM-A336B", "SM-A336B")):
            picture = device(MediaKind.IMAGE, {"IFD0:Make": "samsung", "IFD0:Model": model})
            tags = {"UserData:Author": author, "Samsung:SamsungModel": "SM-X"}
            encoded = {"UserData:Author": author, "Keys:SamsungAndroidUtcOffset": "+0100", "Keys:Model": "SM-X"}
            self.assertEqual({picture, device(MediaKind.VIDEO, tags), device(MediaKind.VIDEO, encoded)}, {picture})
        self.assertEqual(device(MediaKind.VIDEO, {"UserData:Author": "ReplayKitRecording"}), "")

    def test_measuring_finds_positions_that_are_wrong_but_count_as_safe(self) -> None:
        stay = [record(f"{minutes}.jpg", minutes, position=(52.0, 13.0)) for minutes in range(8)]
        self.assertEqual(mistakes(deviations(stay)), [])
        elsewhere = record("elsewhere.jpg", 8, position=(52.1, 13.0))
        found = mistakes(deviations([*stay, elsewhere, record("9.jpg", 9, position=(52.0, 13.0))]))
        self.assertTrue(any(text.startswith("elsewhere.jpg") for text in found), found)

    def test_low_confidence_time_has_map_context_only(self) -> None:
        anchor = record("a.jpg", 0, position=(52.0, 13.0))
        target = record("low.jpg", 1, confidence=Confidence.LOW)
        suggestion = build_gps_suggestions([anchor, target], GpsRepairSettings())[0]
        self.assertEqual(suggestion.status, GpsSuggestionStatus.MANUAL)
        self.assertIsNone(suggestion.position)

    def test_pair_beyond_review_cap_is_manual(self) -> None:
        before = record("a.jpg", 0, position=(52.0, 13.0))
        target = record("target.jpg", 150)
        after = record("b.jpg", 300, position=(52.0, 13.01))
        suggestion = build_gps_suggestions([before, target, after], GpsRepairSettings())[0]
        self.assertEqual(suggestion.status, GpsSuggestionStatus.MANUAL)


class GpsMetadataTests(unittest.TestCase):
    def test_unsigned_exiftool_dms_uses_separate_hemisphere_tags(self) -> None:
        coords = gps_coordinates(
            {
                "GPS:GPSLatitude": "33 deg 51' 32.40\"",
                "GPS:GPSLatitudeRef": "South",
                "GPS:GPSLongitude": "71 deg 12' 36.00\"",
                "GPS:GPSLongitudeRef": "West",
            }
        )
        self.assertAlmostEqual(coords[0], -33.859)
        self.assertAlmostEqual(coords[1], -71.21)

    def test_iso6709_quicktime_coordinates_are_read(self) -> None:
        self.assertEqual(
            gps_coordinates({"Keys:GPSCoordinates": "+52.520008+013.404954/"}),
            (52.520008, 13.404954),
        )

    def test_position_is_found_next_to_the_empty_one_of_a_phone(self) -> None:
        empty = "0 deg 0' 0.00\" N, 0 deg 0' 0.00\" E"
        tags = {
            "Composite:GPSLatitude": "0 deg 0' 0.00\" N",
            "Composite:GPSLongitude": "0 deg 0' 0.00\" E",
            "Composite:GPSPosition": empty,
            "UserData:GPSCoordinates": empty,
        }
        self.assertIsNone(gps_coordinates(tags))
        self.assertEqual(gps_coordinates(tags | {"Keys:GPSCoordinates": "43.7731 11.256"}), (43.7731, 11.256))

    def test_writer_uses_exif_for_png_and_iso6709_for_mp4(self) -> None:
        png = gps_write_arguments(MediaKind.IMAGE, {}, Position(-33.5, -70.6))
        video = gps_write_arguments(MediaKind.VIDEO, {}, Position(52.52, 13.405))
        self.assertIn("-GPS:GPSLatitudeRef=S", png)
        self.assertIn("-GPS:GPSLongitudeRef=W", png)
        coordinates = "+52.520000+013.405000/"
        self.assertEqual(video, [f"-Keys:GPSCoordinates={coordinates}", f"-UserData:GPSCoordinates={coordinates}"])

    def test_hemisphere_left_by_a_phone_without_a_fix_is_overwritten(self) -> None:
        tags = {"GPS:GPSLatitudeRef": "North", "GPS:GPSLongitudeRef": "East"}
        for empty in (
            {},
            {"GPS:GPSLatitude": "", "GPS:GPSLongitude": ""},
            {"GPS:GPSLatitude": "99 deg 0' 0.00\"", "GPS:GPSLongitude": "181 deg 0' 0.00\""},
        ):
            arguments = gps_write_arguments(MediaKind.IMAGE, tags | empty, Position(-33.5, -70.6))
            self.assertLessEqual({"-GPS:GPSLatitudeRef=S", "-GPS:GPSLongitudeRef=W"}, set(arguments))

    def test_added_position_replaces_every_placeholder(self) -> None:
        position = Position(52.52, 13.405)
        information = "(none) Role=shooting Lat=0.00000 Lon=0.00000 Alt=0.00 Body=earth Notes="
        video = {"UserData:GPSCoordinates": "0 0", "UserData:LocationInformation": information}
        arguments = gps_write_arguments(MediaKind.VIDEO, video, position)
        self.assertIn("-UserData:GPSCoordinates=+52.520000+013.405000/", arguments)
        self.assertEqual(
            [argument for argument in arguments if argument.endswith("=")], ["-UserData:LocationInformation="]
        )
        picture = {
            "GPS:GPSLatitude": "",
            "GPS:GPSLongitude": "",
            "XMP-exif:GPSLatitude": "0",
            "XMP-exif:GPSLongitude": "0",
        }
        arguments = gps_write_arguments(MediaKind.IMAGE, picture, position)
        self.assertEqual(
            [argument for argument in arguments if argument.endswith("=")],
            ["-XMP-exif:GPSLatitude=", "-XMP-exif:GPSLongitude="],
        )

    def test_refused_exiftool_write_fails_with_the_actual_reason(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / "photo.heic"
            path.write_bytes(b"image")
            target = GpsRepairRecord(path, root, MediaKind.IMAGE, BASE, Confidence.HIGH, False)
            assignment = GpsAssignment(target, Position(52.52, 13.405), GpsSuggestionMethod.MANUAL)
            empty = RawMetadata(str(path), {})
            with (
                patch("vmp.pipeline.gps_repair._read_one", return_value=empty),
                patch(
                    "vmp.tools.tag_writing.run_exiftool",
                    return_value=exiftool_result(REFUSED_STDOUT),
                ),
            ):
                report = apply_gps_assignments([assignment], settings_from_payload({}), create_backups=False)
        self.assertEqual(report.changed, 0)
        self.assertEqual(report.failed, 1)
        self.assertIn("nicht verändert", report.entries[0].error)

    def test_file_changed_since_the_scan_gets_no_position(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / "photo.jpg"
            path.write_bytes(b"image")
            target = GpsRepairRecord(path, root, MediaKind.IMAGE, BASE, Confidence.HIGH, False, size=5, modified_ns=1)
            assignment = GpsAssignment(target, Position(52.52, 13.405), GpsSuggestionMethod.INTERPOLATED)
            with (
                patch("vmp.pipeline.gps_repair._read_one", return_value=RawMetadata(str(path), {})),
                patch("vmp.tools.tag_writing.run_exiftool") as process,
            ):
                report = apply_gps_assignments([assignment], settings_from_payload({}), create_backups=False)
        self.assertIn("neu scannen", report.entries[0].error)
        process.assert_not_called()

    def test_unwrapped_map_longitude_is_folded_back_into_range(self) -> None:
        # Leaflet reports 200.0 for a click on the world copy east of the
        # dateline; -160.0 is the same meridian.
        self.assertEqual(normalize_position(48.0, 200.0), (48.0, -160.0))
        self.assertEqual(normalize_position(48.0, -200.0), (48.0, 160.0))
        # An in-range value must survive bit-for-bit, without modulo drift.
        self.assertEqual(normalize_position(52.52, 13.405), (52.52, 13.405))
        self.assertIsNone(normalize_position(91.0, 13.0))
        self.assertIsNone(normalize_position(float("nan"), 13.0))

    def test_out_of_range_assignment_is_rejected_before_any_write(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / "photo.png"
            path.write_bytes(b"image")
            target = GpsRepairRecord(path, root, MediaKind.IMAGE, BASE, Confidence.HIGH, False)
            assignment = GpsAssignment(target, Position(48.0, 200.0), GpsSuggestionMethod.MANUAL)
            with (
                patch("vmp.pipeline.gps_repair._read_one") as read_one,
                patch("vmp.tools.tag_writing.run_exiftool") as process,
            ):
                report = apply_gps_assignments([assignment], settings_from_payload({}), create_backups=False)
        self.assertEqual(report.failed, 1)
        self.assertIn("Ungültige Zielkoordinate", report.entries[0].error)
        process.assert_not_called()
        read_one.assert_not_called()

    def test_settings_load_and_clamp_gps_thresholds(self) -> None:
        settings = settings_from_payload(
            {
                "gps_repair": {
                    "single_safe_minutes": 7,
                    "pair_safe_distance_km": 12.5,
                    "cluster_min_anchors": 1,
                    "review_single_max_minutes": 2,
                }
            }
        )
        self.assertEqual(settings.gps_repair.single_safe_minutes, 7)
        self.assertEqual(settings.gps_repair.pair_safe_distance_km, 12.5)
        self.assertEqual(settings.gps_repair.cluster_min_anchors, 3)
        self.assertEqual(settings.gps_repair.review_single_max_minutes, 7)

    def test_apply_creates_backup_manifest_and_accepts_verified_readback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / "photo.png"
            path.write_bytes(b"image")
            target = GpsRepairRecord(
                path=path,
                root=root,
                kind=MediaKind.IMAGE,
                local_dt=BASE,
                confidence=Confidence.HIGH,
                date_only=False,
            )
            assignment = GpsAssignment(target, Position(52.52, 13.405), GpsSuggestionMethod.MANUAL)
            before = RawMetadata(str(path), {})
            after = RawMetadata(
                str(path),
                {"GPS:GPSLatitude": "52.52", "GPS:GPSLongitude": "13.405"},
            )
            with (
                patch("vmp.pipeline.gps_repair._read_one", side_effect=[before, after]),
                patch("vmp.tools.tag_writing.run_exiftool", return_value=exiftool_result()),
            ):
                report = apply_gps_assignments(
                    [assignment],
                    settings_from_payload({}),
                    create_backups=True,
                )
            self.assertEqual(report.changed, 1)
            self.assertTrue(report.entries[0].backup_path and report.entries[0].backup_path.is_file())
            self.assertEqual(len(report.manifest_paths), 1)
            self.assertTrue(report.manifest_paths[0].is_file())

    def test_made_up_gps_time_does_not_stay_next_to_a_real_position(self) -> None:
        stamps = ("GPS:GPSDateStamp", "GPS:GPSTimeStamp")
        after = {"GPS:GPSLatitude": "52.52", "GPS:GPSLongitude": "13.405"}
        for date, is_removed in (("1970:01:01", True), ("2026:07:01", False)):
            with self.subTest(date=date), tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "photo.jpg"
                path.write_bytes(b"image")
                target = GpsRepairRecord(path, path.parent, MediaKind.IMAGE, BASE, Confidence.HIGH, False)
                assignment = GpsAssignment(target, Position(52.52, 13.405), GpsSuggestionMethod.MANUAL)
                tags = dict(zip(stamps, (date, "00:00:00"), strict=True))
                readings = [RawMetadata(str(path), tags), RawMetadata(str(path), after)]
                with (
                    patch("vmp.pipeline.gps_repair._read_one", side_effect=readings),
                    patch("vmp.tools.tag_writing.run_exiftool", return_value=exiftool_result()) as writer,
                ):
                    apply_gps_assignments([assignment], settings_from_payload({}), create_backups=False)
                arguments = writer.call_args.args[0]
                self.assertEqual([f"-{tag}=" in arguments for tag in stamps], [is_removed] * 2)

    def test_failed_or_cancelled_gps_write_never_touches_unbacked_original(self) -> None:
        for cancel in (False, True):
            with self.subTest(cancel=cancel), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                path = root / "photo.jpg"
                path.write_bytes(b"original")
                target = GpsRepairRecord(path, root, MediaKind.IMAGE, BASE, Confidence.HIGH, False)
                assignment = GpsAssignment(target, Position(1, 2), GpsSuggestionMethod.MANUAL)
                empty = RawMetadata(str(path), {})

                def partial_write(args: list[str], **_options: object) -> ProcessResult:
                    Path(args[-1]).write_bytes(b"unverified")
                    return exiftool_result()

                with (
                    patch("vmp.pipeline.gps_repair._read_one", return_value=empty),
                    patch("vmp.tools.tag_writing.run_exiftool", side_effect=partial_write) as writer,
                ):
                    report = apply_gps_assignments(
                        [assignment],
                        settings_from_payload({}),
                        create_backups=False,
                        cancel_callback=lambda cancel=cancel, writer=writer: cancel and writer.called,
                    )
                self.assertEqual(report.cancelled, cancel)
                self.assertEqual(report.failed, int(not cancel))
                self.assertEqual(path.read_bytes(), b"original")
                self.assertEqual(list(root.rglob("*.jpg")), [path])

    def test_apply_skips_a_file_that_gained_gps_without_overwriting_it(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / "photo.png"
            path.write_bytes(b"image")
            target = GpsRepairRecord(path, root, MediaKind.IMAGE, BASE, Confidence.HIGH, False)
            assignment = GpsAssignment(target, Position(1.0, 2.0), GpsSuggestionMethod.MANUAL)
            current = RawMetadata(str(path), {"GPS:GPSLatitude": "52", "GPS:GPSLongitude": "13"})
            with (
                patch("vmp.pipeline.gps_repair._read_one", return_value=current),
                patch("vmp.tools.tag_writing.run_exiftool", return_value=exiftool_result()) as process,
            ):
                report = apply_gps_assignments([assignment], settings_from_payload({}), create_backups=False)
            self.assertEqual(report.changed, 0)
            self.assertEqual(report.failed, 0)
            self.assertTrue(report.entries[0].skipped)
            self.assertIs(report.entries[0].readback, current)
            process.assert_not_called()

    def test_one_file_failure_does_not_block_later_assignments(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            paths = [root / "bad.png", root / "good.png"]
            for path in paths:
                path.write_bytes(b"image")
            assignments = [
                GpsAssignment(
                    GpsRepairRecord(path, root, MediaKind.IMAGE, BASE, Confidence.HIGH, False),
                    Position(52.52, 13.405),
                    GpsSuggestionMethod.MANUAL,
                )
                for path in paths
            ]
            before = RawMetadata(str(paths[1]), {})
            after = RawMetadata(
                str(paths[1]),
                {"GPS:GPSLatitude": "52.52", "GPS:GPSLongitude": "13.405"},
            )
            with (
                patch(
                    "vmp.pipeline.gps_repair._read_one",
                    side_effect=[RuntimeError("broken"), before, after],
                ),
                patch("vmp.tools.tag_writing.run_exiftool", return_value=exiftool_result()),
            ):
                report = apply_gps_assignments(assignments, settings_from_payload({}), create_backups=False)
            self.assertEqual(report.changed, 1)
            self.assertEqual(report.failed, 1)
            self.assertEqual(len(report.entries), 2)


class GpsRepairDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:

        qt_application()

    @patch("vmp.gui.gps.map_panel.webengine_available", return_value=False)
    def test_safe_suggestions_are_chosen_from_the_start(self, _webengine) -> None:
        from PyQt6.QtCore import Qt

        anchors = [
            record("before.jpg", 0, position=(52.0, 13.0)),
            record("after.jpg", 10, position=(52.0, 13.005)),
        ]
        target = record("target.jpg", 5)
        dialog = GpsRepairDialog(
            None,
            [*anchors, target],
            GpsRepairSettings(),
            thumbnail_workers=0,
        )
        try:
            item = dialog.media_list.topLevelItem(0)
            self.assertEqual(item.checkState(0), Qt.CheckState.Checked)
            dialog._choose_none()
            self.assertEqual(item.checkState(0), Qt.CheckState.Unchecked)
            self.assertFalse(dialog.apply_button.isEnabled())
            dialog._choose_safe()
            self.assertEqual(item.checkState(0), Qt.CheckState.Checked)
            self.assertTrue(dialog.apply_button.isEnabled())
        finally:
            dialog.close()

    @patch("vmp.gui.gps.map_panel.webengine_available", return_value=False)
    def test_unfolded_limits_get_their_space_even_in_a_small_window(self, _webengine) -> None:
        from PyQt6.QtWidgets import QToolButton

        dialog = GpsRepairDialog(None, [record("target.jpg", 5)], GpsRepairSettings(), thumbnail_workers=0)
        self.addCleanup(dialog.close)
        dialog.show()
        dialog.resize(1, 1)
        for button in dialog.findChildren(QToolButton):
            if button.isCheckable():
                button.click()
        qt_application().processEvents()
        self.assertGreaterEqual(dialog.limits_panel.height(), dialog.limits_panel.minimumSizeHint().height())

    @patch("vmp.gui.gps.map_panel.webengine_available", return_value=False)
    def test_geometry_position_is_relative_to_parent_top_left(self, _webengine) -> None:
        from PyQt6.QtCore import QPoint
        from PyQt6.QtWidgets import QWidget

        parent = QWidget()
        parent.move(80, 70)
        target = record("target.jpg", 5)
        first = GpsRepairDialog(None, [target], GpsRepairSettings(), thumbnail_workers=0)
        try:
            first.setParent(parent, first.windowFlags())
            first.move(parent.frameGeometry().topLeft() + QPoint(45, 35))
            saved = first.result_geometry()
        finally:
            first.close()

        parent.move(280, 190)
        restored = GpsRepairDialog(
            parent,
            [target],
            GpsRepairSettings(),
            geometry=saved,
            thumbnail_workers=0,
        )
        try:
            offset = restored.frameGeometry().topLeft() - parent.frameGeometry().topLeft()
            self.assertEqual(offset, QPoint(45, 35))
        finally:
            restored.close()
            parent.close()

    @patch("vmp.gui.gps.map_panel.webengine_available", return_value=False)
    def test_map_always_contains_device_specific_used_anchors(self, _webengine) -> None:
        records = [
            record("iphone-before.jpg", 0, position=(52.0, 13.0)),
            record("canon-1.jpg", 3, position=(52.1, 13.1), make="Canon", model="R6"),
            record("canon-2.jpg", 4, position=(52.2, 13.2), make="Canon", model="R6"),
            record("target.jpg", 5),
            record("canon-3.jpg", 6, position=(52.3, 13.3), make="Canon", model="R6"),
            record("canon-4.jpg", 7, position=(52.4, 13.4), make="Canon", model="R6"),
            record("iphone-after.jpg", 10, position=(52.0, 13.005)),
        ]
        dialog = GpsRepairDialog(None, records, GpsRepairSettings(), thumbnail_workers=0)
        try:
            scene = dialog.map_panel._bridge.scene
            used = {point["label"].split(" · ", 1)[0] for point in scene["context"] if point["immediate"]}
            self.assertEqual(used, {"iphone-before.jpg", "iphone-after.jpg"})
        finally:
            dialog.close()

    @patch("vmp.gui.gps.map_panel.webengine_available", return_value=False)
    def test_apply_report_survives_repairing_the_last_missing_file(self, _webengine) -> None:
        """Writing the final missing positions empties the tree without a crash.

        Regression: tree.clear() re-emits selection changes for paths that the
        rebuilt (now empty) suggestion dict no longer contains; the KeyError
        escaping the Qt slot aborted the whole process via qFatal.
        """
        from PyQt6.QtWidgets import QMessageBox

        records = [
            record("anchor.jpg", 0, position=(52.0, 13.0)),
            record("t1.jpg", 5),
            record("t2.jpg", 10),
        ]
        dialog = GpsRepairDialog(None, records, GpsRepairSettings(), thumbnail_workers=0)
        try:
            entries = []
            for name in ("t1.jpg", "t2.jpg"):
                path = Path("C:/trip") / name
                dialog.media_list.clearSelection()
                dialog.media_list.setCurrentItem(dialog.media_list._items[path])
                dialog.media_list._items[path].setSelected(True)
                dialog.map_panel.move_pin(52.001, 13.001)
                dialog.take_over()
                assignment = dialog.review.manual[path]
                readback = RawMetadata(
                    str(path),
                    {"GPS:GPSLatitude": "52.001", "GPS:GPSLongitude": "13.001"},
                )
                entries.append(GpsRepairEntryResult(assignment=assignment, success=True, readback=readback))
            report = GpsRepairReport(run_id="run", entries=entries)

            with patch.object(QMessageBox, "exec", return_value=QMessageBox.StandardButton.Ok):
                dialog.apply_report(report)

            self.assertEqual(dialog.media_list.topLevelItemCount(), 0)
            self.assertFalse(dialog.review.suggestions)
            self.assertFalse(dialog.review.chosen)
            self.assertFalse(dialog.review.manual)
            self.assertFalse(dialog.accept_button.isEnabled())
        finally:
            dialog.close()

    @patch("vmp.gui.gps.map_panel.webengine_available", return_value=False)
    def test_manual_position_advances_past_the_edited_selection(self, _webengine) -> None:
        records = [
            record("before.jpg", 0, position=(52.0, 13.0)),
            record("target-1.jpg", 5),
            record("target-2.jpg", 10),
            record("target-3.jpg", 15),
            record("after.jpg", 20, position=(52.01, 13.01)),
        ]
        dialog = GpsRepairDialog(None, records, GpsRepairSettings(), thumbnail_workers=0)
        try:
            target_1 = Path("C:/trip/target-1.jpg")
            target_2 = Path("C:/trip/target-2.jpg")
            target_3 = Path("C:/trip/target-3.jpg")
            first = dialog.media_list._items[target_1]
            second = dialog.media_list._items[target_2]
            dialog.media_list.clearSelection()
            dialog.media_list.setCurrentItem(first)
            first.setSelected(True)
            second.setSelected(True)
            dialog.map_panel.move_pin(52.005, 13.005)

            dialog.take_over()

            self.assertIn(target_1, dialog.review.manual)
            self.assertIn(target_2, dialog.review.manual)
            self.assertEqual(dialog.media_list.active_path(), target_3)
            self.assertEqual(dialog.media_list.selectedItems(), [dialog.media_list._items[target_3]])
        finally:
            dialog.close()

    def _review_dialog(self, records: list[GpsRepairRecord]) -> GpsRepairDialog:
        """Show a dialog without a map."""
        with patch("vmp.gui.gps.map_panel.webengine_available", return_value=False):
            dialog = GpsRepairDialog(None, records, GpsRepairSettings(), thumbnail_workers=0)
        self.addCleanup(dialog.close)
        dialog.show()
        dialog.activateWindow()
        dialog.media_list.setFocus()
        qt_application().processEvents()
        return dialog

    def test_keys_decide_and_go_on_until_nothing_is_open(self) -> None:
        from PyQt6.QtCore import Qt
        from PyQt6.QtTest import QTest

        anchor = record("anchor.jpg", 0, position=(52.0, 13.0))
        targets = [
            record(name, minutes) for name, minutes in (("safe.jpg", 1), ("a.jpg", 5), ("b.jpg", 6), ("c.jpg", 7))
        ]
        dialog = self._review_dialog([anchor, *targets])
        _safe, a, b, c = (target.path for target in targets)
        files = dialog.media_list
        self.assertEqual(files.active_path(), a)
        self.assertIn("3", dialog._selection_label.text())
        files.setCurrentItem(files._items[b])
        QTest.keyClick(files, Qt.Key.Key_Return)
        self.assertEqual(files.active_path(), c)
        QTest.keyClick(files, Qt.Key.Key_Delete)
        self.assertEqual(files.active_path(), a, "the search starts over at the end of the list")
        QTest.keyClick(files, Qt.Key.Key_Return)
        self.assertEqual((dialog.review.chosen, dialog.review.declined), ({_safe, a, b}, {c}))
        self.assertFalse(dialog.review.manual)
        self.assertIn("alles geprüft", dialog._selection_label.text())

    def test_place_of_a_neighbour_can_be_taken_over(self) -> None:
        near, far = record("near.jpg", 0, position=(52.0, 13.0)), record("far.jpg", 100, position=(52.05, 13.0))
        target = record("target.jpg", 20)
        dialog = self._review_dialog([near, far, target])
        self.assertEqual(list(dialog.timeline._cards), [near.path, target.path, far.path])
        self.assertEqual(dialog.accept_button.text(), "Vorschlag übernehmen")
        dialog.timeline._cards[near.path].click()
        self.assertEqual(dialog.accept_button.text(), "Pin übernehmen")
        self.assertEqual(dialog.timeline._cards[near.path]._note.text(), "gleicher Ort")
        dialog.take_over()
        self.assertEqual(dialog.review.position_of(target.path), near.position)

    def test_decisions_survive_new_limits(self) -> None:
        anchor = record("anchor.jpg", 0, position=(52.0, 13.0))
        targets = [record(name, minutes) for name, minutes in (("a.jpg", 1), ("b.jpg", 2), ("c.jpg", 5), ("d.jpg", 6))]
        settings = GpsRepairSettings()
        review = GpsReview([anchor, *targets], settings)
        a, b, c, d = (target.path for target in targets)
        self.assertEqual(review.chosen, {a, b})
        review.choose(a, False)
        review.choose(c, True)
        settings.single_safe_minutes = 1
        review.recalculate()
        self.assertEqual((review.chosen, review.declined), ({c}, {a}))
        settings.single_safe_minutes = 10
        review.recalculate()
        self.assertEqual((review.chosen, review.declined), ({b, c, d}, {a}))

    def _neighbours_of_target(self, *others: GpsRepairRecord) -> list[str]:
        """Return the names of the cards before and after ``target.jpg`` at minute 0."""
        records = [*others, record("target.jpg", 0)]
        suggestions = build_gps_suggestions(records, GpsRepairSettings())
        suggestion = next(found for found in suggestions if found.target.path.name == "target.jpg")
        before, after = neighbours(records, suggestion)
        return [found.path.name for found in (*before, *after)]

    def test_neighbours_from_the_day_before_only_appear_when_the_reason_names_them(self) -> None:
        here, far = (52.0, 13.0), (52.07, 13.0)
        close = record("close.jpg", -1, position=here)
        for case, other, is_shown in (
            ("far away and long ago", record("other.jpg", 1080, position=far), False),
            ("far away but recent", record("other.jpg", 35, position=far), True),
            ("long ago at the same place", record("other.jpg", 1080, position=here), True),
        ):
            with self.subTest(case):
                shown = self._neighbours_of_target(close, other)
                self.assertEqual(shown, ["close.jpg", "other.jpg"] if is_shown else ["close.jpg"])

    def test_neighbours_that_are_too_far_apart_are_shown_with_the_reason(self) -> None:
        before, after = record("a.jpg", -1000, position=(52.0, 13.0)), record("b.jpg", 1000, position=(48.0, 9.0))
        self.assertEqual(self._neighbours_of_target(before, after), ["a.jpg", "b.jpg"])

    def test_a_series_without_positions_stays_visible_beside_the_anchor(self) -> None:
        anchor = record("anchor.jpg", -4, position=(52.0, 13.0))
        series = [record(f"series{minute}.jpg", minute) for minute in (-3, -2, -1)]
        self.assertEqual(self._neighbours_of_target(anchor, *series), ["anchor.jpg", "series-1.jpg"])

    def test_a_card_without_a_position_leads_to_its_file(self) -> None:
        anchor = record("anchor.jpg", 0, position=(52.0, 13.0))
        first, second = record("first.jpg", 1), record("second.jpg", 5)
        dialog = self._review_dialog([anchor, first, second])
        self.assertEqual(dialog.media_list.active_path(), second.path)
        dialog._filter_combo.setCurrentIndex(2)
        self.assertTrue(dialog.media_list.is_filtered_out(first.path))
        card = dialog.timeline._cards[first.path]
        self.assertEqual(card._note.text(), "ohne GPS")
        card.click()
        self.assertEqual(dialog.media_list.active_path(), first.path)
        self.assertFalse(dialog.media_list.is_filtered_out(first.path))

    def test_ratings_keep_their_color_in_selected_rows(self) -> None:
        apply_design(qt_application(), "light")
        dialog = self._review_dialog([record("anchor.jpg", 0, position=(52.0, 13.0)), record("safe.jpg", 1)])
        dialog.setStyleSheet(stylesheet())
        files = dialog.media_list
        for is_selected in (False, True):
            files.topLevelItem(0).setSelected(is_selected)
            area = files.visualItemRect(files.topLevelItem(0))
            area.setLeft(files.header().sectionPosition(2))
            picture = files.viewport().grab(area).toImage()
            colors = [picture.pixelColor(x, y) for x in range(picture.width()) for y in range(picture.height())]
            greenest = max(color.green() - color.red() for color in colors)
            self.assertGreater(greenest, 60, f"selected: {is_selected}")

    @patch("vmp.gui.gps.map_panel.webengine_available", return_value=False)
    def test_pin_from_the_page_is_wrapped_and_range_checked(self, _webengine) -> None:
        records = [record("anchor.jpg", 0, position=(52.0, 13.0)), record("target.jpg", 5)]
        dialog = GpsRepairDialog(None, records, GpsRepairSettings(), thumbnail_workers=0)
        try:
            dialog.map_panel.move_pin(48.0, 200.0)
            self.assertEqual(dialog.map_panel.pin, (48.0, -160.0))

            # A latitude cannot be wrapped; keep the previous draft instead.
            dialog.map_panel.move_pin(120.0, 13.0)
            self.assertEqual(dialog.map_panel.pin, (48.0, -160.0))
        finally:
            dialog.close()


class GpsRepairCompletionTests(unittest.TestCase):
    def test_result_dialog_is_deferred_past_worker_finished_signal(self) -> None:
        from unittest.mock import Mock

        from vmp.core.models import AppSettings
        from vmp.gui.main.overlay_flow import OverlayFlowMixin

        class Flow(OverlayFlowMixin):
            pass

        flow = Flow()
        flow.results = []
        flow.plans = []
        flow._backup_paths = {}
        flow.settings_model = AppSettings()
        flow.status_label = Mock()
        flow._set_busy = Mock()
        flow.table = Mock()
        flow._update_badges = Mock()
        flow._gps_repair_dialog = Mock()
        callbacks = []
        report = GpsRepairReport(run_id="run")

        with patch(
            "vmp.gui.main.overlay_flow.QTimer.singleShot",
            side_effect=lambda _delay, callback: callbacks.append(callback),
        ):
            flow._gps_repair_finished(report)

        flow._gps_repair_dialog.apply_report.assert_not_called()
        self.assertEqual(len(callbacks), 1)
        callbacks[0]()
        flow._gps_repair_dialog.apply_report.assert_called_once_with(report)

    def test_repairing_a_video_keeps_its_ffprobe_fields(self) -> None:
        from unittest.mock import Mock

        from vmp.core.models import (
            AnalysisResult,
            AppSettings,
            MediaItem,
            MediaPlan,
            ResolvedTimestamp,
        )
        from vmp.gui.main.overlay_flow import OverlayFlowMixin

        root = Path("C:/trip")
        item = MediaItem(path=root / "clip.mp4", root=root, kind=MediaKind.VIDEO)
        # ExifTool alone reports none of these for a typical MP4; the scan
        # filled them in from FFprobe afterwards.
        scanned = AnalysisResult(
            item=item,
            metadata=RawMetadata(str(item.path), {}),
            resolved=ResolvedTimestamp(BASE, None, None, Confidence.HIGH),
            status=PlanStatus.OK,
            width=3840,
            height=2160,
            codec="hevc",
            fps=59.94,
        )

        class Flow(OverlayFlowMixin):
            pass

        flow = Flow()
        flow.results = [scanned]
        flow.plans = [MediaPlan(analysis=scanned)]
        flow._row_by_path = {item.path: 0}
        flow._backup_paths = {}
        flow.settings_model = AppSettings()
        flow.status_label = Mock()
        flow._set_busy = Mock()
        flow.table = Mock()
        flow._update_badges = Mock()
        flow._gps_repair_dialog = None

        target = GpsRepairRecord(item.path, root, MediaKind.VIDEO, BASE, Confidence.HIGH, False)
        entry = GpsRepairEntryResult(
            assignment=GpsAssignment(target, Position(52.52, 13.405), GpsSuggestionMethod.MANUAL),
            success=True,
            readback=RawMetadata(
                str(item.path),
                {"GPS:GPSLatitude": "52.52", "GPS:GPSLongitude": "13.405"},
            ),
        )
        flow._gps_repair_finished(GpsRepairReport(run_id="run", entries=[entry]))

        repaired = flow.results[0]
        self.assertIsNot(repaired, scanned)
        self.assertEqual(
            (repaired.width, repaired.height, repaired.codec, repaired.fps),
            (3840, 2160, "hevc", 59.94),
        )
        self.assertIs(flow.plans[0].analysis, repaired)


if __name__ == "__main__":
    unittest.main()
