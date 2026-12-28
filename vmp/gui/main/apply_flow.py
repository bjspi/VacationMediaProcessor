"""Apply-run orchestration and post-apply bookkeeping for the main window (mixin)."""

from __future__ import annotations

from PyQt6.QtCore import pyqtSlot
from PyQt6.QtWidgets import QMessageBox

from ...core.i18n import tr
from ...core.logging_config import get_logger
from ...core.models import (
    JPEG_EXTENSIONS,
    ActionKind,
    ApplyItemUpdate,
    ApplyMode,
    MediaKind,
    MediaPlan,
    PipelineReport,
    PlanStatus,
)
from ...metadata import metadata_write_tags
from ...metadata.gps import contradicts_itself, placeholder_tags
from ...metadata.place import place_to_write
from ...planner import build_plans
from ..workers import ApplyWorker, JpegMaintenanceWorker
from .run_confirmation import RunConfirmation, open_steps

LOGGER = get_logger(__name__)


class ApplyFlowMixin:
    """Run buttons, apply worker lifecycle, and per-item plan updates for MainWindow."""

    def _backup_confirmation(self, title: str, question: str, scope: str) -> tuple[str, str]:
        """Return a confirmation title and message for backup-sensitive runs."""
        if self.settings_model.skip_backup:
            return (
                tr("{title} ohne Backup").format(title=title),
                tr(
                    "{question}\nACHTUNG: Backup ist deaktiviert. Originaldateien können {scope} ohne Sicherung ersetzt, verschoben oder gelöscht werden."
                ).format(question=question, scope=scope),
            )
        return title, tr("{question}\nOriginale werden vorher in den Backup-Ordner kopiert.").format(question=question)

    def _open_plans(self) -> list[MediaPlan]:
        """Return the plans of all files that are not finished.

        Earlier versions left a placeholder beside some positions, which only Full normalize
        corrects. The place may also be missing in files that were finished without it.
        """
        self._sync_settings_from_ui()  # The mode may have been changed a moment ago.
        settings = self.settings_model.metadata
        corrects_positions = settings.apply_mode == ApplyMode.FULL_NORMALIZE
        return [
            plan
            for plan in self.plans
            if plan.analysis.status != PlanStatus.DONE
            or (corrects_positions and contradicts_itself(plan.analysis.metadata.tags))
            or place_to_write(plan.analysis, settings) is not None
        ]

    def run_all(self) -> None:
        """Apply the full prepared plan, skipping already-processed (DONE) files."""
        if self.root is None or not self.plans:
            LOGGER.warning("Run all ignored root=%s plans=%s", self.root, len(self.plans))
            return
        plans = self._open_plans()
        LOGGER.info("Run all requested plans=%s (filtered %s DONE)", len(plans), len(self.plans) - len(plans))
        if not plans:
            QMessageBox.information(self, tr("Nichts zu tun"), tr("Alle Dateien wurden bereits verarbeitet (DONE)."))
            return
        self.run_plans(plans, tr("Alle aktiv geplanten Schritte ausführen?"))

    def run_images(self) -> None:
        """Apply prepared plans for image files, skipping already-processed (DONE) files."""
        plans = [plan for plan in self._open_plans() if plan.analysis.item.kind == MediaKind.IMAGE]
        LOGGER.info("Run images requested image_plans=%s total_plans=%s", len(plans), len(self.plans))
        if not plans:
            QMessageBox.information(
                self, tr("Nichts zu tun"), tr("Alle Bild-Dateien wurden bereits verarbeitet (DONE).")
            )
            return
        self.run_plans(plans, tr("Alle geplanten Bild-Schritte ausführen?"))

    def run_videos(self) -> None:
        """Apply prepared plans for video files, skipping already-processed (DONE) files."""
        plans = [plan for plan in self._open_plans() if plan.analysis.item.kind == MediaKind.VIDEO]
        LOGGER.info("Run videos requested video_plans=%s total_plans=%s", len(plans), len(self.plans))
        if not plans:
            QMessageBox.information(
                self, tr("Nichts zu tun"), tr("Alle Video-Dateien wurden bereits verarbeitet (DONE).")
            )
            return
        self.run_plans(plans, tr("Alle geplanten Video-Schritte ausführen?"))

    def run_selected(self) -> None:
        """Apply prepared plans for selected rows only."""
        rows = self.table.selected_rows()
        plans = [self.plans[row] for row in rows if 0 <= row < len(self.plans)]
        LOGGER.info("Run selected requested rows=%s plans=%s", rows, len(plans))
        self.run_plans(plans, tr("{count} ausgewählte Datei(en) verarbeiten?").format(count=len(plans)))

    def run_jpeg_maintenance(self) -> None:
        """Run the standalone JPEG orientation/thumbnail maintenance workflow."""
        if self.root is None:
            LOGGER.warning("JPEG maintenance requested without root")
            QMessageBox.warning(self, tr("Kein Ordner"), tr("Bitte zuerst einen Ordner öffnen."))
            return
        if self._block_if_busy():
            return
        self._sync_settings_from_ui()
        LOGGER.info("JPEG maintenance requested root=%s xnconvert=%s", self.root, self.settings_model.tools.xnconvert)
        if (
            not self.settings_model.images.jpeg_rotate_by_exif
            and not self.settings_model.images.jpeg_rebuild_exif_thumbnail
        ):
            LOGGER.warning("JPEG maintenance blocked because no option is enabled")
            QMessageBox.information(
                self,
                "JPG Fix",
                tr("Bitte mindestens eine JPG-Fix-Option für JPG Fix (EXIF-Rotation/Thumbnail) aktivieren."),
            )
            return
        title, message = self._backup_confirmation(
            "JPG Fix",
            tr("Alle JPG/JPEG-Dateien im gewählten Ordner mit JPG Fix (EXIF-Rotation/Thumbnail) warten?"),
            tr("beim JPG Fix (EXIF-Rotation/Thumbnail)"),
        )
        answer = QMessageBox.question(
            self,
            title,
            message,
        )
        if answer != QMessageBox.StandardButton.Yes:
            LOGGER.info("JPEG maintenance cancelled by user")
            return
        self._set_busy(True)
        self.status_label.setText(tr("JPG Fix (EXIF-Rotation/Thumbnail) läuft..."))
        LOGGER.info("Starting JPEG maintenance worker")
        self._start_worker(JpegMaintenanceWorker(self.root, self.settings_model), self.on_jpeg_maintenance_finished)

    def run_plans(self, plans: list[MediaPlan], question: str) -> None:
        """Apply a provided set of plans."""
        if self.root is None or not plans:
            LOGGER.warning("Run plans ignored root=%s plans=%s", self.root, len(plans))
            QMessageBox.information(self, tr("Nichts ausgewählt"), tr("Keine passenden Pläne ausgewählt."))
            return
        if self._block_if_busy():
            return
        requested_paths = [plan.analysis.item.path for plan in plans]
        # Sidebar changes are debounced for responsive editing. Apply must flush
        # that pending rebuild synchronously; otherwise an old conversion plan
        # can run with the just-changed settings.
        self._workflow_refresh_timer.stop()
        self._apply_workflow_refresh()
        if self._block_if_busy():
            # The names need places that are being looked up now.
            return
        if self.results:
            current_by_path = {plan.analysis.item.path: plan for plan in self.plans}
            plans = [current_by_path[path] for path in requested_paths if path in current_by_path]
        if not plans:
            LOGGER.warning("Run plans became empty after synchronizing the workflow plan")
            QMessageBox.information(self, tr("Nichts ausgewählt"), tr("Keine passenden Pläne ausgewählt."))
            return
        actionable_count = sum(1 for plan in plans if plan.actions)
        LOGGER.info(
            "Run plans requested plans=%s actionable=%s question=%s exiftool=%s xnconvert=%s ffmpeg=%s",
            len(plans),
            actionable_count,
            question,
            self.settings_model.tools.exiftool,
            self.settings_model.tools.xnconvert,
            self.settings_model.tools.ffmpeg,
        )
        if not self._confirm_run(plans, question):
            return
        self._set_readback_diff_paths(None)
        self._set_busy(True)
        LOGGER.info("Starting apply worker plans=%s", len(plans))
        worker = ApplyWorker(self.root, plans, self.settings_model)
        worker.itemUpdated.connect(self.on_apply_item_updated)
        self._start_worker(worker, self.on_apply_finished)

    def _confirm_run(self, plans: list[MediaPlan], question: str) -> bool:
        """Ask whether to run; the user may also go to one of the tools the files still need."""
        title, message = self._backup_confirmation(tr("Verarbeiten"), question, tr("in diesem Lauf"))
        steps = open_steps(self, [plan.analysis for plan in plans])
        confirmation = RunConfirmation(self, title, message, steps)
        is_confirmed = confirmation.exec() == RunConfirmation.DialogCode.Accepted
        confirmation.deleteLater()
        if confirmation.chosen_step is not None:
            LOGGER.info("Run plans postponed for %s", confirmation.chosen_step.button_text)
            confirmation.chosen_step.open_tool()
        elif not is_confirmed:
            LOGGER.info("Run plans cancelled by user")
        return is_confirmed

    @pyqtSlot(object)
    def on_apply_item_updated(self, update: ApplyItemUpdate) -> None:
        """Apply one finished-file update to its table row without rebuilding the table."""
        row = self._row_by_path.get(update.source_path)
        if row is None:
            LOGGER.warning("Apply item update could not find row for source=%s", update.source_path)
            return
        if update.changed:
            self._mark_applied(row, update)
        elif update.errors:
            # The original is untouched, so the file stays planned and can be retried.
            analysis = self.plans[row].analysis
            if analysis.status != PlanStatus.DONE:
                analysis.status = PlanStatus.WARN
            analysis.warnings.extend(error for error in update.errors if error not in analysis.warnings)
        else:
            return
        self.table.update_row(row, self.plans[row])
        self._stats_timer.start()
        if row in self.table.selected_rows():
            self.update_selection()

    def _mark_applied(self, row: int, update: ApplyItemUpdate) -> None:
        """Point a finished row at its published file and remember its backup and old size."""
        plan = self.plans[row]
        analysis = plan.analysis
        old_path = analysis.item.path
        final_path = update.final_path or old_path
        plan.final_path = final_path
        written_tags, deleted_tags = metadata_write_tags(analysis, self.settings_model.metadata)
        # Other deleted tags stay: a later correction of the time still needs them as evidence.
        for tag in set(placeholder_tags(analysis.metadata.tags)).intersection(deleted_tags):
            analysis.metadata.tags.pop(tag, None)
        analysis.metadata.tags.update(written_tags)
        analysis.was_processed |= self.settings_model.metadata.apply_mode == ApplyMode.FULL_NORMALIZE
        is_correction_waiting = analysis.has_corrected_time and not any(
            action.kind == ActionKind.WRITE_CORRECTED_TIME for action in plan.actions
        )
        if not is_correction_waiting:
            analysis.status = PlanStatus.DONE
            analysis.before_correction = None
        if update.original_size is not None and update.current_size is not None:
            self._original_sizes[final_path] = update.original_size
            analysis.item.size, analysis.item.modified_ns = update.current_size, update.current_modified_ns
        if update.backup_path is not None:
            self._backup_paths[final_path] = update.backup_path
        self._row_by_path[final_path] = row
        if final_path != old_path:
            LOGGER.info("Apply item update path: %s -> %s", old_path, final_path)
            self.table.previews.move(old_path, final_path)
            analysis.item.path = final_path
            analysis.metadata.source_file = str(final_path)
            for action in plan.actions:
                action.source = final_path
        if is_correction_waiting:
            # The workflow only renamed or cleaned up the file, so there is still something to do.
            self.plans[row] = build_plans([analysis], self.settings_model)[0]

    def on_apply_finished(self, report: PipelineReport) -> None:
        """Show apply report."""
        LOGGER.info(
            "Apply finished in GUI run_id=%s changed=%s skipped=%s errors=%s",
            report.run_id,
            report.changed,
            report.skipped,
            len(report.errors),
        )
        self.status_label.setText(tr("Apply abgeschlossen."))
        message = tr(
            "Run: {run_id}\nGeändert: {changed}\nÜbersprungen: {skipped}\nWarnungen: {warnings}\nFehler: {errors}"
        ).format(
            run_id=report.run_id,
            changed=report.changed,
            skipped=report.skipped,
            warnings=len(report.warnings),
            errors=len(report.errors),
        )
        if report.errors:
            message += "\n\n" + "\n".join(report.errors[:10])
        self._set_readback_diff_paths(self._readback_manifest_paths_for_run(report.run_id))
        QMessageBox.information(self, tr("Fertig"), message)
        self._update_stats()
        self._update_badges()
        self._set_busy(False)

    def on_jpeg_maintenance_finished(self, report: PipelineReport) -> None:
        """Show the JPEG maintenance report."""
        for result in self.results:
            if result.item.suffix in JPEG_EXTENSIONS:
                result.item.remember_size()
        self._set_busy(False)
        self.status_label.setText(tr("JPG Fix (EXIF-Rotation/Thumbnail) abgeschlossen."))
        message = tr("Run: {run_id}\nBearbeitet: {changed}\nÜbersprungen: {skipped}\nFehler: {errors}").format(
            run_id=report.run_id,
            changed=report.changed,
            skipped=report.skipped,
            errors=len(report.errors),
        )
        if report.errors:
            message += "\n\n" + "\n".join(report.errors[:10])
        QMessageBox.information(self, tr("JPG Fix fertig"), message)
