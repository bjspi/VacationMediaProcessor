"""Backup lookup and diff-tool launching for processed media (main window mixin)."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from PyQt6.QtWidgets import QMenu, QMessageBox

from ...core.generated_dirs import diff_temp_dir, manifest_dir
from ...core.i18n import tr
from ...core.logging_config import get_logger
from ...core.models import MediaKind, MediaPlan, PlanStatus
from ...core.processes import (
    expand_command_template,
    launch_command_template,
    run_exiftool,
)
from ..common.backup_discovery import discover_backup_path_for_plan
from ..common.icons import Icon, themed_icon

LOGGER = get_logger(__name__)


class DiffActionsMixin:
    """Diff templates, backup path resolution, and EXIF text diffs for MainWindow."""

    def open_readback_diff(self) -> None:
        """Open the latest Before/After EXIF JSONs in the configured text diff tool."""
        if self._readback_diff_paths is None:
            QMessageBox.information(
                self, tr("Before/After-Diff"), tr("Noch kein erfolgreicher Before/After-JSON-Lauf vorhanden.")
            )
            return
        before_path, after_path = self._readback_diff_paths
        if not before_path.exists() or not after_path.exists():
            self._set_readback_diff_paths(None)
            QMessageBox.warning(
                self, tr("Before/After-Diff"), tr("Die Before/After-JSON-Dateien wurden nicht gefunden.")
            )
            return
        template = self.settings_model.diff_tools.text.strip()
        if not template:
            QMessageBox.information(self, tr("Before/After-Diff"), tr("Textdiff ist nicht konfiguriert."))
            return
        try:
            launch_command_template(template, source=before_path, target=after_path)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(
                self, tr("Before/After-Diff"), tr("Konnte Textdiff nicht starten:\n{error}").format(error=exc)
            )

    def _set_readback_diff_paths(self, paths: tuple[Path, Path] | None) -> None:
        """Store and expose the latest successful Before/After JSON pair."""
        self._readback_diff_paths = paths
        self.workflow.run.readback_diff_button.setEnabled(paths is not None)
        if paths is None:
            self.workflow.run.readback_diff_button.setToolTip(tr("Before/After-JSON mit Textdiff öffnen"))
            return
        before_path, after_path = paths
        self.workflow.run.readback_diff_button.setToolTip(
            tr("Before/After-JSON mit Textdiff öffnen:\nLinks: {before_path}\nRechts: {after_path}").format(
                before_path=before_path, after_path=after_path
            )
        )

    def _readback_manifest_paths_for_run(self, run_id: str) -> tuple[Path, Path] | None:
        """Return the expected Before/After JSON paths for an apply run when they exist."""
        if self.root is None:
            return None
        folder = manifest_dir(self.root)
        before_path = folder / f"{run_id}_before.json"
        after_path = folder / f"{run_id}_after.json"
        if before_path.exists() and after_path.exists():
            return before_path, after_path
        return None

    # -- comparing one file with its original --------------------------------- #

    def _original_of(self, plan: MediaPlan) -> Path | None:
        """Return the backup of a processed file, or None when there is nothing to compare."""
        current = plan.analysis.item.path
        if plan.analysis.status != PlanStatus.DONE or not current.exists():
            return None
        backup = self._backup_paths.get(current)
        if backup is None or not backup.exists():
            # Processed in an earlier session, or without a backup in this one.
            backup = discover_backup_path_for_plan(plan)
        if backup is not None:
            self._backup_paths[current] = backup
        return backup

    def _media_diff_template(self, plan: MediaPlan) -> str:
        """Return the command that compares two images or two videos."""
        tools = self.settings_model.diff_tools
        return (tools.image if plan.analysis.item.kind == MediaKind.IMAGE else tools.video).strip()

    def _add_diff_actions(self, menu: QMenu, plan: MediaPlan) -> None:
        """Offer the configured diff tools for a processed file that still has its original."""
        original = self._original_of(plan)
        if original is None:
            return
        menu.addSeparator()
        media_template = self._media_diff_template(plan)
        if media_template:
            is_image = plan.analysis.item.kind == MediaKind.IMAGE
            label = tr("Difftool 1 (Bilder): {tool}") if is_image else tr("Difftool 2 (Videos): {tool}")
            icon = themed_icon(Icon.PAIRS if is_image else Icon.VIDEO_PROGRAM)
            action = menu.addAction(icon, label.format(tool=_tool_name(media_template)))
            action.triggered.connect(lambda: self._open_media_diff(plan))
        text_template = self.settings_model.diff_tools.text.strip()
        if text_template:
            label = tr("Exiftool -> Textdiff: {tool}").format(tool=_tool_name(text_template))
            action = menu.addAction(themed_icon(Icon.TEXT_DIFF), label)
            action.triggered.connect(lambda: self._open_exif_diff(plan))

    def _open_media_diff(self, plan: MediaPlan) -> bool:
        """Compare the picture with its original; return False when that is not possible."""
        template = self._media_diff_template(plan)
        original = self._original_of(plan)
        if original is None or not template:
            return False
        try:
            launch_command_template(template, source=original, target=plan.analysis.item.path)
        except Exception as exc:  # noqa: BLE001 - the command comes from the user
            QMessageBox.warning(self, "Diff Tool", tr("Konnte Diff-Tool nicht starten:\n{error}").format(error=exc))
        return True

    def _open_exif_diff(self, plan: MediaPlan) -> None:
        """Compare the metadata with those of the original in the text diff tool."""
        original = self._original_of(plan)
        if original is None:
            return
        try:
            before_path, after_path = self._write_exif_snapshots(plan, original)
            launch_command_template(self.settings_model.diff_tools.text.strip(), source=before_path, target=after_path)
        except Exception as exc:
            LOGGER.exception("Could not launch the metadata diff for %s", plan.analysis.item.path)
            QMessageBox.warning(
                self, tr("ExifTool -> Textdiff"), tr("Konnte Textdiff nicht starten:\n{error}").format(error=exc)
            )

    def _write_exif_snapshots(self, plan: MediaPlan, original: Path) -> tuple[Path, Path]:
        """Write the metadata of the original and of the current file as JSON."""
        folder = diff_temp_dir(plan.analysis.item.root)
        folder.mkdir(parents=True, exist_ok=True)
        name = f"{datetime.now():%Y%m%d_%H%M%S_%f}_{plan.analysis.item.path.stem}"
        before_path = folder / f"{name}_before_exif.json"
        after_path = folder / f"{name}_after_exif.json"
        self._write_exif_snapshot(original, before_path)
        self._write_exif_snapshot(plan.analysis.item.path, after_path)
        return before_path, after_path

    def _write_exif_snapshot(self, source: Path, target: Path) -> None:
        """Write everything ExifTool finds in one file."""
        exiftool = self.settings_model.tools.exiftool
        result = run_exiftool([exiftool, "-j", "-a", "-G1", "-s", "-all:all", str(source)])
        payload = json.loads(result.stdout)
        target.write_text(json.dumps(payload, indent=2, ensure_ascii=False, sort_keys=True), encoding="utf-8")


def _tool_name(template: str) -> str:
    """Return the name of the program that a diff command starts."""
    try:
        program, *_arguments = expand_command_template(template, source=Path("source"), target=Path("target"))
    except ValueError:
        return tr("nicht konfiguriert")
    return Path(program.strip('"')).stem
