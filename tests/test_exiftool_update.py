"""ExifTool updates: only a verified release that starts may replace the version in use."""

from __future__ import annotations

import hashlib
import io
import tempfile
import unittest
import zipfile
from datetime import date
from email.message import Message
from pathlib import Path
from unittest.mock import patch

from tests.qt_app import qt_application
from vmp.core.models import AppSettings
from vmp.gui.main.update_reminder import UpdateReminderMixin, is_check_due
from vmp.gui.settings import SettingsDialog
from vmp.tools.exiftool_release import ExifToolRelease, UpdateCancelled, UpdateError, install_release, latest_release

_MODULE = "vmp.tools.exiftool_release"
_CHECKSUMS = b"""\
SHA2-256(Image-ExifTool-13.70.tar.gz)= ccbdf91d0d1ce9e2178f543eade27fc68353b9ee9f69f153d97506a4705484b9
SHA2-256(exiftool-13.70_32.zip)= 8c6bca1157f5a36154bc479b4955ad0e4681bbc287ea20f61346225bbcdc940c
SHA2-256(exiftool-13.70_64.zip)= e57d6ad01bbfe958f42fecdf9d5ff9aaa8ab6307910fc7a9fef0a34454fabd77
SHA1(exiftool-13.70_64.zip)= 07a80f523222d6f9625f680648750ae9af788db3
"""


class _Response(io.BytesIO):
    """An HTTP response with a fixed content."""

    def __init__(self, content: bytes) -> None:
        super().__init__(content)
        self.headers = Message()
        self.headers["Content-Length"] = str(len(content))


def _package() -> bytes:
    """Build a package laid out like the official one."""
    content = io.BytesIO()
    with zipfile.ZipFile(content, "w") as archive:
        archive.writestr("exiftool-13.70_64/exiftool(-k).exe", b"program")
        archive.writestr("exiftool-13.70_64/exiftool_files/exiftool.pl", b"script")
    return content.getvalue()


class ReleaseTests(unittest.TestCase):
    def test_latest_release_is_the_64_bit_package(self) -> None:
        with patch(f"{_MODULE}.urllib.request.urlopen", return_value=_Response(_CHECKSUMS)):
            release = latest_release()
        self.assertEqual(release.version, "13.70")
        self.assertTrue(release.sha256.startswith("e57d6ad0"))

    def test_versions_are_compared_as_numbers(self) -> None:
        release = ExifToolRelease("13.70", "")
        for installed, is_newer in ((None, True), ("13.33", True), ("9.99", True), ("13.70", False), ("14.00", False)):
            with self.subTest(installed=installed):
                self.assertEqual(release.is_newer_than(installed), is_newer)


class InstallTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.releases = Path(folder.name) / "tools" / "exiftool"
        self.package = _package()
        self.release = ExifToolRelease("13.70", hashlib.sha256(self.package).hexdigest())
        self._patch("settings_dir", return_value=Path(folder.name))
        self._patch("urllib.request.urlopen", side_effect=lambda *_, **__: _Response(self.package))
        self._patch("installed_version", side_effect=lambda path: self.runs_as if Path(path).is_file() else None)
        self.runs_as: str | None = "13.70"

    def _patch(self, name: str, **options: object) -> None:
        patcher = patch(f"{_MODULE}.{name}", **options)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _install(self, keep: tuple[str, ...] = (), is_cancelled: bool = False) -> Path:
        return install_release(self.release, keep=keep, on_progress=lambda _: None, is_cancelled=lambda: is_cancelled)

    def _older_release(self, version: str) -> Path:
        program = self.releases / f"exiftool-{version}_64" / "exiftool.exe"
        program.parent.mkdir(parents=True)
        program.touch()
        return program

    def test_only_versions_still_in_use_stay(self) -> None:
        previous, unused = self._older_release("13.60"), self._older_release("13.50")
        program = self._install(keep=("exiftool", str(previous)))
        self.assertEqual(program.read_bytes(), b"program")
        self.assertTrue((program.parent / "exiftool_files" / "exiftool.pl").is_file())
        self.assertTrue(previous.is_file())
        self.assertFalse(unused.parent.exists())

    def test_nothing_is_unpacked_from_a_cancelled_or_altered_download(self) -> None:
        with self.assertRaises(UpdateCancelled):
            self._install(is_cancelled=True)
        self.package += b"!"
        with self.assertRaises(UpdateError):
            self._install()
        self.assertFalse(self.releases.exists())

    def test_a_version_that_does_not_start_is_removed(self) -> None:
        self.runs_as = None
        with self.assertRaises(UpdateError):
            self._install()
        self.assertEqual(list(self.releases.iterdir()), [])


class UpdateRowTests(unittest.TestCase):
    def test_new_version_applies_on_save_and_can_be_taken_back(self) -> None:
        qt_application()
        settings = AppSettings()
        with (
            patch("vmp.gui.settings.dialog.save_settings"),
            patch("vmp.gui.settings.command_tools.resolve_executable", side_effect=lambda path: path),
        ):
            dialog = SettingsDialog(settings)
            dialog.command_tools.exiftool_update._on_installed("new.exe")
            self.assertEqual(settings.tools.exiftool, "exiftool")
            dialog.save()
            self.assertEqual((settings.tools.exiftool, settings.tools.exiftool_previous), ("new.exe", "exiftool"))

            dialog = SettingsDialog(settings)
            dialog.command_tools.exiftool_update._go_back()
            dialog.save()
        self.assertEqual((settings.tools.exiftool, settings.tools.exiftool_previous), ("exiftool", "new.exe"))


class _Window(UpdateReminderMixin):
    """The parts of the main window the reminder uses."""

    def __init__(self, *, is_busy: bool = False, answer: bool = False) -> None:
        self.settings_model = AppSettings()
        self.installed: list[ExifToolRelease] = []
        self.questions = 0
        self._is_busy = is_busy
        self._answer = answer

    def _has_running_work(self) -> bool:
        return self._is_busy

    def _wants_exiftool(self, installed: str | None, release: ExifToolRelease) -> bool:
        self.questions += 1
        return self._answer

    def install_exiftool(self, release: ExifToolRelease) -> None:
        self.installed.append(release)


class ReminderTests(unittest.TestCase):
    release = ExifToolRelease("13.70", "")

    @classmethod
    def setUpClass(cls) -> None:
        qt_application()

    def test_check_is_due_once_a_week(self) -> None:
        today = date(2026, 12, 24)
        for last_check, is_due in (("", True), ("2026-12-24", False), ("2026-12-18", False), ("2026-12-17", True)):
            with self.subTest(last_check=last_check):
                self.assertEqual(is_check_due(AppSettings(exiftool_update_checked_on=last_check), today), is_due)
        self.assertFalse(is_check_due(AppSettings(exiftool_update_check=False), today))

    def test_only_a_newer_version_is_offered_and_only_yes_downloads_it(self) -> None:
        for installed, answer, questions, downloads in (
            ("13.70", True, 0, 0),
            ("13.33", False, 1, 0),
            ("13.33", True, 1, 1),
        ):
            with self.subTest(installed=installed, answer=answer):
                window = _Window(answer=answer)
                window._on_exiftool_checked(installed, self.release)
                self.assertEqual((window.questions, len(window.installed)), (questions, downloads))
                self.assertNotEqual(window.settings_model.exiftool_update_checked_on, "")

    def test_running_work_postpones_the_question_to_the_next_start(self) -> None:
        window = _Window(is_busy=True)
        window._on_exiftool_checked("13.33", self.release)
        self.assertEqual((window.questions, window.settings_model.exiftool_update_checked_on), (0, ""))


if __name__ == "__main__":
    unittest.main()
