"""Creates the Qt application and shows the main window."""

from __future__ import annotations

import sys
from types import TracebackType

from PyQt6.QtCore import QLocale, Qt
from PyQt6.QtGui import QIcon
from PyQt6.QtWidgets import QApplication, QMessageBox

from ..core.i18n import init_language, tr
from ..core.logging_config import get_logger
from ..core.settings import load_settings
from .common.theme import AppStyle, app_icon_path, apply_design
from .main import MainWindow

LOGGER = get_logger(__name__)

# Lives until the process ends. A preview that is still being decoded when the window closes
# reports to Qt afterwards, which crashes if the application is gone by then.
_application: QApplication | None = None


def _report_unexpected_error(kind: type[BaseException], error: BaseException, trace: TracebackType | None) -> None:
    """Log and show an error nobody handled; without this hook PyQt would end the app at once."""
    LOGGER.critical("Unexpected error", exc_info=(kind, error, trace))
    QMessageBox.critical(None, tr("Fehler"), f"{kind.__name__}: {error}")


def run_app() -> int:
    """Run the Qt application."""
    global _application
    # Required before the QApplication exists so the Trip Lasso QtWebEngine map
    # renders (otherwise the embedded web view stays black).
    QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts, True)
    # QtWebEngine's Chromium needs argv[0]; an empty list crashes it with
    # "the program name is not passed to QCoreApplication".
    app = _application = QApplication(sys.argv or ["vacation-media-processor"])
    sys.excepthook = _report_unexpected_error
    # Resolve the UI language before any window builds its (translated) strings.
    settings = load_settings()
    init_language(settings.language, QLocale.system().name())
    app.setStyle(AppStyle(app.style()))
    # Unrolling a tooltip looks jerky as soon as the mouse moves on to the next widget.
    app.setEffectEnabled(Qt.UIEffect.UI_AnimateTooltip, False)
    apply_design(app, settings.theme)
    app.setWindowIcon(QIcon(str(app_icon_path())))
    window = MainWindow()

    def keep(replacement: MainWindow) -> None:
        """Hold on to the window that took over after another language or design was chosen."""
        nonlocal window
        window = replacement
        window.replaced.connect(keep)

    window.replaced.connect(keep)
    window.show()
    window.warn_about_missing_tools()
    window.check_for_exiftool_update()
    return app.exec()
