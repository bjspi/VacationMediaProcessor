"""Keeps the plans in step with the workflow settings (main window mixin)."""

from __future__ import annotations

from PyQt6.QtWidgets import QApplication

from ...core.models import AnalysisResult, PlanStatus
from ...metadata import analyze_item, carry_over_probe_fields
from ...planner import build_plans


class PlanRefreshMixin:
    """Rebuilds plans, and analyses where needed, after a setting was changed."""

    def _on_workflow_settings_changed(self) -> None:
        """Plan again after a change that affects what a run does."""
        self._schedule_workflow_refresh()

    def _on_analysis_settings_changed(self) -> None:
        """Interpret the timestamps again after a change that affects them."""
        self._analysis_refresh_pending = True
        self._schedule_workflow_refresh()

    def _schedule_workflow_refresh(self) -> None:
        """Debounce workflow changes before rebuilding all plans."""
        self._workflow_refresh_timer.start()

    def _refresh_when_idle(self) -> None:
        """Apply the latest settings, but neither behind an open question nor during a run."""
        if QApplication.activeModalWidget() is not None or self._has_running_work():
            self._workflow_refresh_timer.start()
            return
        self._apply_workflow_refresh()

    def _apply_workflow_refresh(self) -> None:
        """Apply the latest workflow settings to the current plan list."""
        if self._has_running_work():
            return
        self._sync_settings_from_ui()
        if self._analysis_refresh_pending:
            self._reanalyze_results_for_current_settings()
            self._analysis_refresh_pending = False
        self._refresh_plans_from_results()
        self._look_up_missing_places()

    def _sync_settings_from_ui(self) -> None:
        """Copy the workflow panel into the settings model."""
        self.workflow.store(self.settings_model)

    def _refresh_plans_from_results(self) -> None:
        """Rebuild the current plans from the latest results and active settings."""
        if self.results:
            self.plans = build_plans(self.results, self.settings_model)
            # The files are the same as before, so their sizes need not be read again.
            self.table.show_plans(self.plans, self._original_sizes)
            self.update_selection()
            self._refresh_active_buttons()
        self._update_badges()

    def _reanalyze_results_for_current_settings(self) -> None:
        """Interpret the timestamps of all unprocessed files again."""
        self.results = [self._reanalyzed(result) for result in self.results]

    def _reanalyzed(self, previous: AnalysisResult) -> AnalysisResult:
        """Return the analysis for the current settings; finished, unread or corrected files stay as they are."""
        if previous.status == PlanStatus.DONE or not previous.metadata.tags or previous.has_corrected_time:
            return previous
        refreshed = analyze_item(previous.item, previous.metadata, self.settings_model.metadata)
        # FFprobe may have enriched these fields after the ExifTool analysis;
        # a pure timestamp re-analysis must not discard that information.
        return carry_over_probe_fields(refreshed, previous)
