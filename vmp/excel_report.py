"""Excel export of the current plan.

A module of its own because openpyxl takes more than half a second to import; the GUI only
loads it when the user exports.
"""

from __future__ import annotations

from itertools import chain
from pathlib import Path

from openpyxl import Workbook
from openpyxl.cell.cell import TYPE_STRING
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet

from .core.models import AppSettings, MediaPlan
from .reports import debug_row, missing_exif_rows, preview_row

_HEADER_BACKGROUND_COLOR = "1F4E78"
_HEADER_TEXT_COLOR = "FFFFFF"
_HEADER_FILL = PatternFill(start_color=_HEADER_BACKGROUND_COLOR, fill_type="solid")
_HEADER_FONT = Font(color=_HEADER_TEXT_COLOR, bold=True)
_HEADER_ALIGNMENT = Alignment(horizontal="center", vertical="center")
_FIRST_ROW_BELOW_HEADER = "A2"

_MIN_COLUMN_WIDTH = 12
_MAX_COLUMN_WIDTH = 80
_COLUMN_PADDING = 2


def _write_sheet(sheet: Worksheet, headers: list[str], rows: list[list[str]]) -> None:
    """Fill a sheet with a colored header, filters and fitting column widths."""
    sheet.append(headers)
    for row in rows:
        sheet.append(row)
    for cell in chain.from_iterable(sheet.iter_rows()):
        # A file named "=a.jpg" is not a formula.
        cell.data_type = TYPE_STRING
    for cell in sheet[1]:
        cell.fill = _HEADER_FILL
        cell.font = _HEADER_FONT
        cell.alignment = _HEADER_ALIGNMENT
    sheet.auto_filter.ref = sheet.dimensions
    sheet.freeze_panes = _FIRST_ROW_BELOW_HEADER
    for number, column in enumerate(zip(headers, *rows, strict=True), start=1):
        width = max(map(len, column)) + _COLUMN_PADDING
        sheet.column_dimensions[get_column_letter(number)].width = min(max(width, _MIN_COLUMN_WIDTH), _MAX_COLUMN_WIDTH)


def export_excel_report(plans: list[MediaPlan], output_path: Path, settings: AppSettings) -> None:
    """Export dry-run, core debug, and missing-EXIF review sheets."""
    workbook = Workbook()
    preview_sheet = workbook.active
    preview_sheet.title = "DryRunPreview"
    debug_sheet = workbook.create_sheet("CoreDatetimeDebug")
    missing_sheet = workbook.create_sheet("MissingExifReview")

    _write_sheet(
        preview_sheet,
        ["Status", "Type", "Confidence", "File", "Local", "Offset", "UTC", "Bucket", "Rename", "Actions", "Warnings"],
        [preview_row(plan, settings) for plan in plans],
    )
    _write_sheet(
        debug_sheet,
        ["File", "Status", "LOCAL", "LOCAL Source", "OFFSET", "OFFSET Source", "UTC", "UTC Source", "Notes"],
        [debug_row(plan) for plan in plans],
    )
    _write_sheet(
        missing_sheet,
        ["File", "Type", "Resolved Local", "Confidence", "Suggestion"],
        missing_exif_rows([plan.analysis for plan in plans]),
    )
    output_path.parent.mkdir(parents=True, exist_ok=True)
    workbook.save(output_path)
