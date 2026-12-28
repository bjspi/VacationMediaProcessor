"""The tabs of the settings dialog. Each one shows, checks and stores its own options."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from PyQt6.QtCore import QLocale
from PyQt6.QtWidgets import QCheckBox, QComboBox, QLabel, QLineEdit, QPushButton, QSpinBox

from ...core.i18n import available_languages, current_language, resolve_language, tr
from ...core.models import AppSettings
from ...core.processes import command_template_error
from ...map_providers import provider_by_id
from ..common.form_rows import choice_combo, setting_spinbox, stepper
from ..common.icons import Icon, themed_icon
from ..common.map_provider import MapProviderCombo
from ..common.tool_launcher import launch_helper_tool
from .base import SMALL_BUTTON_WIDTH, Problem, SettingsTab


class DiffToolsTab(SettingsTab):
    """Command templates for before/after comparisons."""

    def __init__(self, settings: AppSettings) -> None:
        hint = tr(
            "Vorlagen für Links/Rechts-Vergleiche. Verwende $source für links/Backup/Before "
            "und $target für rechts/aktuell/After."
        )
        super().__init__(tr("Difftools"), hint)
        self.image_edit = self._add_template_row(
            tr("Bilder"), settings.diff_tools.image, tr('z. B. "C:\\Tool\\imgdiff.exe" "$source" "$target"')
        )
        self.video_edit = self._add_template_row(
            "Videos",
            settings.diff_tools.video,
            tr('z. B. "C:\\Tool\\viddiff.exe" /left "$source" /right "$target"'),
        )
        self.text_edit = self._add_template_row(
            tr("Textdiff"), settings.diff_tools.text, tr('z. B. "C:\\Tool\\textdiff.exe" "$source" "$target"')
        )

    def _add_template_row(self, label: str, value: str, placeholder: str) -> QLineEdit:
        """Add a field for a command template."""
        edit = QLineEdit(value)
        edit.setPlaceholderText(placeholder)
        self.form.addRow(label, edit)
        return edit

    def problem(self) -> Problem | None:
        """Reject the first template whose program cannot be started."""
        for name, edit in (
            (tr("Bilder-Difftool"), self.image_edit),
            (tr("Video-Difftool"), self.video_edit),
            (tr("Textdiff"), self.text_edit),
        ):
            template = edit.text().strip()
            error = command_template_error(template) if template else None
            if error is not None:
                message = tr(
                    "{name} kann so nicht gespeichert werden.\n\n{error}\n\n"
                    "Bitte die konkrete .exe angeben, nicht nur den Tool-Ordner."
                )
                return Problem(tr("{name} ungültig").format(name=name), message.format(name=name, error=error))
        return None

    def store(self, settings: AppSettings) -> None:
        """Store the templates."""
        settings.diff_tools.image = self.image_edit.text().strip()
        settings.diff_tools.video = self.video_edit.text().strip()
        settings.diff_tools.text = self.text_edit.text().strip()


class GuiToolsTab(SettingsTab):
    """Quick launchers for optional desktop programs."""

    def __init__(self, settings: AppSettings, root: Path | None) -> None:
        super().__init__(
            "Standalone GUI Tools",
            tr("Diese Programme sind Schnellstarter und werden von der Automatik nicht benötigt."),
        )
        # XnView MP is a browser, so it opens the current folder right away.
        folder = [str(root)] if root is not None else []
        self.xnconvert_gui_edit = self._add_launch_row("XnConvert", settings.tools.xnconvert_gui, [])
        self.xnviewmp_edit = self._add_launch_row("XnView MP", settings.tools.xnviewmp, folder)
        self.shutter_edit = self._add_launch_row("Shutter Encoder", settings.tools.shutter_encoder, [])

    def _add_launch_row(self, display_name: str, value: str, arguments: list[str]) -> QLineEdit:
        """Add a path field with an additional launch button."""
        launch_button = QPushButton()
        launch_button.setObjectName("miniButton")
        launch_button.setIcon(themed_icon(Icon.EXPLORER))
        launch_button.setToolTip(tr("{name} öffnen").format(name=display_name))
        launch_button.setFixedWidth(SMALL_BUTTON_WIDTH)
        edit = self._add_path_row(display_name, value, launch_button)
        launch_button.clicked.connect(lambda: launch_helper_tool(self, edit.text(), display_name, arguments))
        return edit

    def store(self, settings: AppSettings) -> None:
        """Store the program paths."""
        settings.tools.xnconvert_gui = self.xnconvert_gui_edit.text().strip()
        settings.tools.xnviewmp = self.xnviewmp_edit.text().strip()
        settings.tools.shutter_encoder = self.shutter_edit.text().strip()


class MiscTab(SettingsTab):
    """Language, design, table and how much runs in parallel."""

    def __init__(self, settings: AppSettings, preview_table_font: Callable[[int], None] | None) -> None:
        super().__init__(
            tr("Oberfläche"),
            tr("UI-Optionen und Parallelität für interaktive Vorschauen, Bildverarbeitung und ExifTool-Reads."),
        )
        self.language_combo = self._language_combo(settings.language)
        self.theme_combo = choice_combo(
            settings.theme, ((tr("Wie Windows"), "auto"), (tr("Hell"), "light"), (tr("Dunkel"), "dark"))
        )
        self.previews_check = QCheckBox(tr("Vorschaubilder in der Tabelle"))
        self.previews_check.setChecked(settings.table_previews)
        self.whole_previews_check = QCheckBox(tr("Vorschaubilder in Hoch- und Querformat statt zugeschnitten"))
        self.whole_previews_check.setChecked(settings.table_previews_whole)
        self.whole_previews_check.setEnabled(settings.table_previews)
        self.previews_check.toggled.connect(self.whole_previews_check.setEnabled)
        self.folder_drop_combo = choice_combo(
            settings.folder_drop_behavior,
            ((tr("Nachfragen"), "ask"), (tr("Ordner ergänzen"), "add"), (tr("Vorhandene Liste ersetzen"), "replace")),
        )
        self.folder_drop_combo.setToolTip(
            tr("Legt fest, was beim Drag & Drop von Ordnern auf eine bereits geöffnete Dateiliste passiert.")
        )
        self.lasso_cache_combo = choice_combo(
            settings.lasso_thumbnail_cache_mode, (("RAM", "ram"), ("Disk", "disk"), (tr("Aus"), "off"))
        )
        self.table_font_spin = setting_spinbox(settings, "table_font_size", " pt")
        self.image_workers_spin = setting_spinbox(settings.images, "parallel_workers")
        self.lasso_workers_spin = setting_spinbox(settings, "lasso_thumbnail_workers")
        self.pair_workers_spin = setting_spinbox(settings, "pair_check_workers")
        self.exiftool_batch_size_spin = setting_spinbox(settings, "exiftool_read_batch_size")
        self.exiftool_parallel_batches_spin = setting_spinbox(settings, "exiftool_parallel_batches")
        if preview_table_font is not None:
            self.table_font_spin.valueChanged.connect(preview_table_font)

        self.form.addRow(tr("Sprache / Language"), self.language_combo)
        self.form.addRow("Design", self.theme_combo)
        self.form.addRow("", self.previews_check)
        self.form.addRow("", self.whole_previews_check)
        self.form.addRow(QLabel(tr("Drag & Drop bei geöffneter Liste")), self.folder_drop_combo)
        self._add_stepper_row(tr("Tabellenschrift"), self.table_font_spin)
        self.form.addRow("Lasso Thumbnail Cache", self.lasso_cache_combo)
        self._add_stepper_row(tr("Bildverarbeitung parallel"), self.image_workers_spin)
        self._add_stepper_row(tr("Lasso Thumbnails parallel"), self.lasso_workers_spin)
        self._add_stepper_row(tr("Paarprüfung Thumbnails parallel"), self.pair_workers_spin)
        self._add_stepper_row(tr("ExifTool Dateien pro Batch"), self.exiftool_batch_size_spin)
        self._add_stepper_row(tr("ExifTool Batches parallel"), self.exiftool_parallel_batches_spin)

    def _add_stepper_row(self, label: str, spinbox: QSpinBox) -> None:
        """Add a number field with minus/plus buttons."""
        self.form.addRow(label, stepper(spinbox))

    @staticmethod
    def _language_combo(selected: str) -> QComboBox:
        """Offer the system language and every installed catalog under its native name."""
        system_name = _native_language_name(resolve_language("auto", QLocale.system().name()))
        automatic = (tr("Automatisch (System: {name})").format(name=system_name), "auto")
        languages = ((_native_language_name(code), code) for code in available_languages())
        combo = choice_combo(selected, (automatic, *languages))
        combo.setToolTip(
            tr(
                "Aktive Sprache / active language: {name}. Eine Änderung wird nach dem Speichern sofort übernommen."
            ).format(name=_native_language_name(current_language()))
        )
        return combo

    def store(self, settings: AppSettings) -> None:
        """Store all interface and parallelism options."""
        settings.language = str(self.language_combo.currentData())
        settings.theme = str(self.theme_combo.currentData())
        settings.table_previews = self.previews_check.isChecked()
        settings.table_previews_whole = self.whole_previews_check.isChecked()
        settings.folder_drop_behavior = str(self.folder_drop_combo.currentData())
        settings.table_font_size = self.table_font_spin.value()
        settings.lasso_thumbnail_cache_mode = str(self.lasso_cache_combo.currentData())
        settings.images.parallel_workers = self.image_workers_spin.value()
        settings.lasso_thumbnail_workers = self.lasso_workers_spin.value()
        settings.pair_check_workers = self.pair_workers_spin.value()
        settings.exiftool_read_batch_size = self.exiftool_batch_size_spin.value()
        settings.exiftool_parallel_batches = self.exiftool_parallel_batches_spin.value()


class MapsTab(SettingsTab):
    """Map source shared by the Trip Lasso and the GPS tools."""

    def __init__(self, settings: AppSettings) -> None:
        super().__init__(
            tr("Karten"),
            tr("Diese Kartenquelle wird zentral im Reise-Lasso und in allen GPS-Werkzeugen verwendet."),
        )
        self.provider_combo = MapProviderCombo(provider_by_id(settings.maps.provider))
        self.api_key_edit = QLineEdit(settings.maps.mapy_api_key)
        self.api_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.api_key_edit.setPlaceholderText(tr("API-Key von developer.mapy.com"))
        self.provider_combo.currentIndexChanged.connect(self._update_api_key_state)
        self.form.addRow(tr("Kartenanbieter"), self.provider_combo)
        self.form.addRow(tr("Mapy.com API-Key"), self.api_key_edit)
        self._update_api_key_state()

    def _update_api_key_state(self) -> None:
        """Enable the API-key field only for providers that need one."""
        self.api_key_edit.setEnabled(self.provider_combo.selected().requires_api_key)

    def problem(self) -> Problem | None:
        """Reject a provider whose API key is missing."""
        if self.api_key_edit.text().strip() or not self.provider_combo.selected().requires_api_key:
            return None
        return Problem(
            tr("Mapy.com API-Key fehlt"),
            tr("Bitte einen Mapy.com API-Key eintragen oder einen anderen Kartenanbieter wählen."),
        )

    def store(self, settings: AppSettings) -> None:
        """Store provider and key."""
        settings.maps.provider = self.provider_combo.selected().id
        settings.maps.mapy_api_key = self.api_key_edit.text().strip()


def _native_language_name(code: str) -> str:
    """Return a language in its own words, e.g. "Deutsch" for "de"."""
    name = QLocale(code).nativeLanguageName()
    return name[:1].upper() + name[1:] if name else code
