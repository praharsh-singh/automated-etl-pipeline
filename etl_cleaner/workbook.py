"""The workbook to hand over: a summary and every result, each on its own sheet."""
import io
import re
import zipfile
from datetime import datetime
from pathlib import Path

import pandas as pd
from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from .load import EXCEL_MAX_TEXT
from .report import FONT, write_summary
from .settings import DATE, DECIMAL, REASON, SOURCE_FILE, SOURCE_ROW, WHOLE, Settings
from .values import date_text

# A formatted workbook is held in memory and slow to open when large. Above this many rows,
# all lists together, it holds the summary only and the data goes to separate files.
MAX_ROWS = 100_000

SUMMARY, CLEAN, REJECTED, REVIEW, CHANGES, SOURCES = (
    "Summary", "Clean data", "Rejected", "Review", "Changes", "Row sources")

HEADER_FONT = Font(name=FONT, bold=True, color="FFFFFF")
HEADER_FILL = PatternFill("solid", fgColor="1F3864")
BODY_FONT = Font(name=FONT)
BAD_CELL = PatternFill("solid", fgColor="F8CBAD")
UNUSUAL_CELL = PatternFill("solid", fgColor="FFE699")
ROW_LINE = Border(bottom=Side(style="thin", color="D9D9D9"))
# The indent keeps numbers clear of the next column and headings clear of the filter button.
RIGHT, LEFT = Alignment(horizontal="right", indent=2), Alignment(horizontal="left", indent=1)


def why_data_does_not_fit(result) -> str:
    """Return why the data cannot go into the workbook, or "" when it can."""
    tables = [result.clean_text, result.rejected, result.review, result.changes]
    rows = sum(len(table) for table in tables)
    if rows > MAX_ROWS:
        return f"there are {rows:,} rows to list and the limit is {MAX_ROWS:,}"
    for table in tables:
        for name in table.columns:
            text = table[name].astype(str)
            if (text.str.len() > EXCEL_MAX_TEXT).any():
                return f"'{name}' has a value longer than Excel allows"
            if text.str.contains(ILLEGAL_CHARACTERS_RE).any():
                return f"'{name}' has a control character that Excel cannot store"
    return ""


# Excel's calendar is unreliable before this day, so earlier dates are written as text.
FIRST_EXCEL_DATE = datetime(1900, 3, 1)


def date_format(dates: pd.Series) -> str:
    """Show the time only when some date has one."""
    timed = any(len(date_text(date)) > 10 for date in dates.dropna())
    return "yyyy-mm-dd hh:mm:ss" if timed else "yyyy-mm-dd"


def decimal_format(text: pd.Series) -> str:
    """Two decimals like money, or more when the data has more."""
    longest = text.str.extract(r"\.([0-9]*)$")[0].str.len().max()
    return "#,##0." + "0" * max(2, int(longest) if pd.notna(longest) else 0)


def add_sheet(book: Workbook, title: str, table: pd.DataFrame, formats: dict[str, str],
              marked: pd.DataFrame | None = None, color: PatternFill | None = None) -> None:
    """Add a table. Columns named in formats hold numbers or dates; all others are stored as text."""
    sheet = book.create_sheet(title)
    for position, name in enumerate(table.columns, start=1):
        number_format = formats.get(name)
        values = table[name].astype(object).where(table[name].notna(), None).tolist()
        flagged = marked[name].tolist() if marked is not None and name in marked else None
        alignment = RIGHT if number_format else LEFT

        cell = sheet.cell(1, position, name)
        cell.data_type = "s"
        cell.font, cell.fill, cell.alignment = HEADER_FONT, HEADER_FILL, alignment
        longest = len(name) + 3  # room for the filter button
        for row, value in enumerate(values, start=2):
            cell = sheet.cell(row, position)
            cell.font, cell.border, cell.alignment = BODY_FONT, ROW_LINE, alignment
            if flagged and flagged[row - 2]:
                cell.fill = color
            if value is None or value == "":
                continue
            if isinstance(value, datetime) and value < FIRST_EXCEL_DATE:
                cell.value, cell.data_type = date_text(value), "s"
                continue
            cell.value = value
            if number_format:
                cell.number_format = number_format
                longest = max(longest, len(number_format if isinstance(value, datetime) else f"{value:,.2f}"))
            else:
                # Stored as text, so 00123 keeps its zeros and "=1+1" is not run as a formula.
                cell.data_type = "s"
                longest = max(longest, len(str(value)))
        sheet.column_dimensions[get_column_letter(position)].width = min(longest + 4, 90)
    if table.empty:
        sheet.cell(2, 1, "No rows").font = Font(name=FONT, italic=True, color="7F7F7F")

    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = f"A1:{get_column_letter(len(table.columns))}{len(table) + 1}"
    sheet.print_title_rows = "1:1"
    sheet.page_setup.orientation = "landscape"
    sheet.page_setup.paperSize = sheet.PAPERSIZE_A4
    sheet.page_setup.fitToWidth, sheet.page_setup.fitToHeight = 1, 0
    sheet.sheet_properties.pageSetUpPr.fitToPage = True


def add_data_sheets(book: Workbook, result, settings: Settings) -> None:
    names = settings.column_names

    def own(heading: str) -> str:
        """A heading the tool adds. It must differ from the client's own column names."""
        return f"{heading} (added)" if heading in names else heading

    file, row, clean_row = own("Source file"), own("Source row"), own("Row in Clean data")
    formats = {
        column.name: "0" if column.type == WHOLE
        else decimal_format(result.clean_text[column.name]) if column.type == DECIMAL
        else date_format(result.clean[column.name])
        for column in settings.columns if column.type in (WHOLE, DECIMAL, DATE)
    }
    add_sheet(book, CLEAN, result.clean[names], formats)

    def with_origin(table: pd.DataFrame, first: str) -> pd.DataFrame:
        """Put what the reader needs first: the reason and where the row is."""
        front = pd.DataFrame({own(first): table[REASON], file: table[SOURCE_FILE], row: table[SOURCE_ROW]})
        return pd.concat([front, table[names]], axis=1)

    # The client's own columns are shown as text here, exactly as they were in the file.
    add_sheet(book, REJECTED, with_origin(result.rejected, "Problem"), {row: "0"}, result.bad_cells, BAD_CELL)
    add_sheet(book, REVIEW, with_origin(result.review, "Why to check"), {row: "0"},
              result.unusual_cells, UNUSUAL_CELL)
    add_sheet(book, CHANGES, result.changes.set_axis(
        [file, row, "Column", "Before", "After", "What changed", "Detail"], axis=1), {row: "0"})

    label = settings.id_column or names[0]
    add_sheet(book, SOURCES, pd.DataFrame({
        clean_row: range(2, len(result.clean) + 2),
        label: result.clean_text[label].tolist(),
        file: result.clean[SOURCE_FILE].tolist(),
        row: result.clean[SOURCE_ROW].tolist(),
    }), {clean_row: "0", row: "0"})


def without_text_number_warnings(content: bytes) -> bytes:
    """Tell Excel that numbers stored as text are intended, so IDs get no green triangle.

    openpyxl cannot write this setting, so it is added to the finished file.
    """
    source, target = zipfile.ZipFile(io.BytesIO(content)), io.BytesIO()
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        for item in source.infolist():
            data = source.read(item)
            used = re.search(rb'<autoFilter ref="([A-Z0-9:]+)"', data) if "worksheets/sheet" in item.filename else None
            if used:
                setting = (b'<ignoredErrors><ignoredError sqref="' + used.group(1)
                           + b'" numberStoredAsText="1"/></ignoredErrors>')
                # The file format fixes the order of the parts: this one goes before any of these.
                end = re.search(rb"<(?:drawing|legacyDrawing|tableParts|extLst)\b|</worksheet>", data).start()
                data = data[:end] + setting + data[end:]
            archive.writestr(item, data)
    return target.getvalue()


def write_workbook(result, settings: Settings, places: dict[str, str], with_data: bool, path: Path) -> None:
    book = Workbook()
    book.active.title = SUMMARY
    write_summary(book.active, result.report, places, link=with_data)
    if with_data:
        add_data_sheets(book, result, settings)
    content = io.BytesIO()
    book.save(content)
    path.write_bytes(without_text_number_warnings(content.getvalue()))
