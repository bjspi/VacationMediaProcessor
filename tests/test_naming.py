"""File name patterns, and the names of places they can contain."""

from __future__ import annotations

import tempfile
import unittest
from datetime import datetime
from http.client import BadStatusLine
from pathlib import Path
from unittest.mock import MagicMock, Mock, patch

from vmp.core.models import ApplyMode, AppSettings, MediaItem, MediaKind, Place, RawMetadata
from vmp.gps import places
from vmp.gps.positions import Position
from vmp.metadata import analyze_item
from vmp.naming import NAME_PATTERNS, NamePatternError, file_stem, sample_stem
from vmp.planner import build_plans
from vmp.timestamps.parsing import parse_filename_datetime

_MOMENT = datetime(2026, 5, 5, 15, 56, 3)
_OTHER_READABLE_PATTERNS = ("%Y-%m-%d_%H%M%S", "%Y.%m.%d %H.%M.%S", "%Y%m%dT%H%M%S", "%Y/%m/%Y%m%d_%H%M%S")
_UNUSABLE_PATTERNS = (
    "",
    "%Y%m%d",
    "%H%M%S",
    "%Y%m%d_%H%M%S_{lens}",
    "%Y:%m:%d_%H%M%S",
    "../%Y%m%d%H%M%S",
    "%Q",
    # Day and month in the wrong order, 12 hours instead of 24, and the year only in the name of the folder.
    "%Y%d%m_%H%M%S",
    "%Y%m%d_%I%M%S",
    "%Y/%m%d_%H%M%S",
)
_MANY_FILES = 3000
_PALMA = Position(39.5700, 2.6500)
_NEAR_PALMA = Position(39.5701, 2.6501)
_PALMA_CITY = Place("Palma", "Palma", "Balearische Inseln", "Spanien", "ES")
_BERLIN = Position(52.5200, 13.4000)


def picture(name: str = "a.jpg", model: str = "", place: str = ""):
    """Return the analysis of a picture taken at ``_MOMENT``."""
    path = Path.cwd() / name
    tags = {"ExifIFD:DateTimeOriginal": f"{_MOMENT:%Y:%m:%d %H:%M:%S}", "IFD0:Model": model}
    result = analyze_item(
        MediaItem(path, path.parent, MediaKind.IMAGE), RawMetadata(str(path), tags), AppSettings().metadata
    )
    result.place = Place(name=place)
    return result


class NamePatternTests(unittest.TestCase):
    def test_accepted_patterns_give_names_the_app_can_date_again(self) -> None:
        for pattern in (*NAME_PATTERNS, *_OTHER_READABLE_PATTERNS):
            with self.subTest(pattern):
                sample_stem(pattern)  # raises an error if not
                name = file_stem(pattern, picture(model="FC3582", place="Palma"), _MOMENT)
                self.assertEqual(parse_filename_datetime(name), _MOMENT)

    def test_missing_values_leave_no_separator_behind(self) -> None:
        pattern = "%Y%m%d_%H%M%S_{place}_{camera}"
        self.assertEqual(file_stem(pattern, picture(), _MOMENT), "20260505_155603")
        self.assertEqual(file_stem(pattern, picture(model="FC3582"), _MOMENT), "20260505_155603_FC3582")
        for separator in ("/", "\\"):
            pattern = f"{{place}}{separator}%Y%m%d_%H%M%S"
            self.assertEqual(file_stem(pattern, picture(), _MOMENT), "20260505_155603")

    def test_values_cannot_create_folders_or_illegal_names(self) -> None:
        result = picture(model='HERO11 "Black"', place="Donostia / San Sebastián")
        name = file_stem("%Y%m%d_%H%M%S_{place}_{camera}", result, _MOMENT)
        self.assertEqual(name, "20260505_155603_Donostia-San-Sebastián_HERO11-Black-")

    def test_unusable_patterns_are_refused(self) -> None:
        for pattern in _UNUSABLE_PATTERNS:
            with self.subTest(pattern), self.assertRaises(NamePatternError):
                sample_stem(pattern)

    def test_plan_uses_the_pattern_and_still_avoids_collisions(self) -> None:
        settings = AppSettings()
        settings.metadata.rename_format = "%Y%m%d_%H%M%S_{camera}"
        plans = build_plans([picture("a.jpg", "FC3582"), picture("b.jpg", "FC3582")], settings)
        names = [plan.final_path.name for plan in plans]
        self.assertEqual(names, ["20260505_155603_FC3582.jpg", "20260505_155603_FC3582-2.jpg"])

    def test_files_that_share_a_time_are_numbered_without_trying_every_number_again(self) -> None:
        results = [picture(f"{number}.jpg") for number in range(_MANY_FILES)]
        with patch("vmp.planner.os.path.lexists", return_value=False) as lookup:
            plans = build_plans(results, AppSettings())
        self.assertEqual(len({plan.final_path for plan in plans}), _MANY_FILES)
        self.assertLess(lookup.call_count, 2 * _MANY_FILES)

    def test_numbered_file_keeps_its_number(self) -> None:
        present = {Path.cwd() / name for name in ("20260505_155603.jpg", "20260505_155603-2.jpg")}
        results = [picture(name) for name in ("new.jpg", "20260505_155603-2.jpg", "20260505_155603.jpg")]
        with patch("vmp.planner.os.path.lexists", side_effect=present.__contains__):
            plans = build_plans(results, AppSettings())
        self.assertEqual(
            [plan.final_path.name for plan in plans],
            ["20260505_155603-3.jpg", "20260505_155603-2.jpg", "20260505_155603.jpg"],
        )

    def test_processed_file_does_not_move_into_a_further_subfolder(self) -> None:
        settings = AppSettings()
        settings.metadata.apply_mode = ApplyMode.RENAME_ONLY
        settings.metadata.rename_format = "%Y/%Y%m%d_%H%M%S"
        fresh, renamed, processed = picture("a.jpg"), picture("2026/b.jpg"), picture("2025/c.jpg")
        processed.was_processed = True
        targets = [
            plan.final_path.relative_to(Path.cwd()) for plan in build_plans([fresh, renamed, processed], settings)
        ]
        expected = ("2026/20260505_155603.jpg", "2026/20260505_155603-2.jpg", "2025/20260505_155603.jpg")
        self.assertEqual(targets, list(map(Path, expected)))


class PlaceTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        for patcher in (
            patch.object(places, "settings_dir", return_value=Path(folder.name)),
            patch.object(places, "_SECONDS_PER_REQUEST", 0.0),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    @staticmethod
    def _look_up(*positions: Position) -> dict[Position, Place]:
        """Look up places without anybody watching or cancelling."""
        return places.look_up_places(positions, lambda _current, _total: None, lambda: False)

    def test_neighbors_share_a_request_and_the_disk_saves_the_next_one(self) -> None:
        with patch.object(places, "_request_place", return_value=_PALMA_CITY) as request:
            self.assertEqual(self._look_up(_PALMA, _NEAR_PALMA), {_PALMA: _PALMA_CITY, _NEAR_PALMA: _PALMA_CITY})
            request.assert_called_once()
            self.assertEqual(self._look_up(_PALMA), {_PALMA: _PALMA_CITY})
            request.assert_called_once()

    def test_broken_answer_counts_as_unavailable(self) -> None:
        with patch.object(places.urllib.request, "urlopen", side_effect=BadStatusLine("")):
            self.assertEqual(self._look_up(_PALMA), {})

    def test_coordinates_are_rounded_before_they_leave_the_computer(self) -> None:
        with patch.object(places, "_request_place", return_value=_PALMA_CITY) as request:
            self._look_up(Position(39.5712345, 2.6598765))
        self.assertEqual(request.call_args.args[0], (39.571, 2.66))

    def test_abort_while_waiting_for_the_next_request_sends_nothing_more(self) -> None:
        is_cancelled = Mock(side_effect=[False, True])
        with patch.object(places, "_request_place", return_value=_PALMA_CITY) as request:
            with patch.object(places._request_limit, "wait", side_effect=lambda: is_cancelled.assert_not_called()):
                places.look_up_places([_PALMA], lambda _current, _total: None, is_cancelled)
            request.assert_called_once()
            places.look_up_places([_BERLIN], lambda _current, _total: None, is_cancelled)
            request.assert_called_once()

    def test_places_found_at_the_same_time_are_all_remembered(self) -> None:
        def answer(position: Position) -> Place:
            if position == _PALMA:
                self._look_up(_BERLIN)  # What the Trip Lasso does while the main window waits.
            return Place(city=str(position))

        with patch.object(places, "_request_place", side_effect=answer) as request:
            self._look_up(_PALMA)
            self._look_up(_PALMA, _BERLIN)
        self.assertEqual(request.call_count, 2)

    def test_answer_is_split_into_city_state_and_country(self) -> None:
        fiesole = {"town": "Fiesole", "state": "Toskana", "country": "Italien", "country_code": "it"}
        for address, expected in (
            (fiesole, Place("Fiesole", "Fiesole", "Toskana", "Italien", "IT")),
            ({"island": "Sylt", **fiesole}, Place("Sylt", "Fiesole", "Toskana", "Italien", "IT")),
            ({"county": "Siena", "country": "Italien"}, Place("Siena", "", "", "Italien", "")),
        ):
            with self.subTest(address=address):
                self.assertEqual(places._place_of({"address": address}), expected)
        self.assertEqual(places._place_of({"error": "Unable to geocode"}), Place())

    def test_places_are_asked_for_in_the_language_of_the_app(self) -> None:
        answer = MagicMock()
        answer.__enter__.return_value.read.return_value = b'{"address": {"city": "Palma"}}'
        with patch.object(places.urllib.request, "urlopen", return_value=answer) as request:
            self._look_up(_PALMA)
            self._look_up(_PALMA)
            with patch.object(places, "current_language", return_value="en"):
                self._look_up(_PALMA)
        addresses = [call.args[0].full_url for call in request.call_args_list]
        self.assertEqual([address.rpartition("=")[2] for address in addresses], ["de", "en"])

    def test_unavailable_service_is_asked_once_and_not_remembered(self) -> None:
        with patch.object(places, "_request_place", return_value=None) as request:
            self.assertEqual(self._look_up(_PALMA, _BERLIN), {})
            request.assert_called_once()
        with patch.object(places, "_request_place", return_value=_PALMA_CITY):
            self.assertEqual(self._look_up(_PALMA), {_PALMA: _PALMA_CITY})


if __name__ == "__main__":
    unittest.main()
