"""Summary: one page that says what went in, what came out and why."""
from dataclasses import dataclass
from textwrap import wrap

import pandas as pd
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.hyperlink import Hyperlink
from openpyxl.worksheet.page import PageMargins
from openpyxl.worksheet.worksheet import Worksheet

from .changes import HEADER_CLEANED, HEADER_RENAMED, ROW_REMOVED
from .settings import SOURCE_FILE, Settings
from .transform import Parsed

FONT = "Calibri"
TABLE_HEADER = PatternFill("solid", fgColor="D9E2F3")
COLUMN_WIDTHS = [34, 18, 12, 13, 13, 13, 13, 13, 13]
LINE_HEIGHT = 16
NOTE_LINE = 150  # characters of a note that safely fit on one line across all columns


@dataclass
class ReportData:
    """The counts in the report, separate from its layout so that tests can check them."""
    totals: list[tuple[str, int, str]]  # label, rows, which list has the details
    sources: pd.DataFrame
    columns: pd.DataFrame
    notes: list[str]


def conflict_warning(rows: int, id_column: str) -> str:
    return (f"{rows} rejected rows share a value in '{id_column}' with another valid row but have different "
            "values. If one such value can cover several rows, like an order with several items, it is not a row "
            "ID: remove row_id from the settings and run again.")


def collect(raw: pd.DataFrame, parsed: Parsed, split, changes: pd.DataFrame, skipped: list[str],
            not_read: list[str], settings: Settings) -> ReportData:
    rejected, removed, clean = split.rejected.index, split.removed.index, split.clean
    totals = [
        ("Rows read", len(raw), "input"),
        ("Duplicate rows removed", len(removed), "changes"),
        ("Rows rejected", len(rejected), "rejected"),
        ("Clean rows", len(clean), "clean"),
        ("Clean rows worth a review", len(split.review), "review"),
        ("Cells changed", int((~changes["rule"].isin([HEADER_CLEANED, HEADER_RENAMED, ROW_REMOVED])).sum()), "changes"),
        ("Headings changed", int(changes["rule"].isin([HEADER_CLEANED, HEADER_RENAMED]).sum()), "changes"),
    ]

    origin = raw[SOURCE_FILE]
    names = list(dict.fromkeys(origin))
    sources = pd.DataFrame({
        "Source": names,
        **{title: [int(count) for count in origin.loc[rows].value_counts().reindex(names, fill_value=0)]
           for title, rows in [("Read", raw.index), ("Duplicates removed", removed),
                               ("Rejected", rejected), ("Clean", clean)]},
    })

    lines = []
    for column in settings.columns:
        found, changed = parsed.problems.loc[rejected, column.name], changes[changes["column"] == column.name]["rule"]
        changed = changed[~changed.isin([HEADER_CLEANED, HEADER_RENAMED])]
        blank = int((found == "is blank").sum())
        lines.append({
            "Column": column.name, "Type": column.type, "Required": "yes" if column.required else "no",
            "Spaces trimmed": int(changed.str.contains("trimmed").sum()),
            "Values rewritten": int((changed != "spaces trimmed").sum()),
            "Rejected: blank": blank, "Rejected: unusable": int((found != "").sum()) - blank,
            "Unusual, to review": int((parsed.unusual.loc[clean, column.name] != "").sum()),
            "Blank in clean data": int((parsed.text.loc[clean, column.name] == "").sum()),
        })

    notes = []
    if split.valid_copies:
        notes.append(f"{split.valid_copies} of the {len(rejected)} rejected rows have a valid copy in the clean "
                     f"file, so {len(rejected) - split.valid_copies} rejected rows still need fixing.")
    if split.conflicts:
        notes.append(conflict_warning(split.conflicts, settings.id_column))
    if len(split.review):
        notes.append(f"Clean rows also listed for review, because they look like repeats, share an ID or have "
                     f"unusual values: "
                     f"{len(split.review)}. They were kept.")
    notes += [f"Left out: {problem}" for problem in skipped]
    notes += [f"Not read: {name}" for name in not_read]
    notes.append("Clean means that required values are present and numbers and dates are readable. It does not mean that "
                 "the values are correct.")
    if len(rejected):
        notes.append("A row with problems in two columns is rejected once but counted in both columns above.")
    return ReportData(totals, sources, pd.DataFrame(lines), notes)


def write_summary(sheet: Worksheet, data: ReportData, places: dict[str, str], link: bool) -> None:
    """Fill the sheet. With link, places are sheet names and become links to those sheets."""
    sheet.sheet_view.showGridLines = False
    for position, width in enumerate(COLUMN_WIDTHS, start=1):
        sheet.column_dimensions[get_column_letter(position)].width = width

    def add(values, numbers=(), bold=False, fill=None):
        """Add a row. Columns listed in numbers are right-aligned, headings included."""
        sheet.append(values)
        for position, cell in enumerate(sheet[sheet.max_row][:len(values)]):
            if isinstance(cell.value, str) and cell.value.startswith("="):
                cell.data_type = "s"
            cell.font = Font(name=FONT, bold=bold)
            cell.alignment = Alignment(
                wrap_text=True, vertical="top", indent=1 if position else 0,
                horizontal="right" if position in numbers else "left")
            if position in numbers:
                cell.number_format = "#,##0"
            if fill:
                cell.fill = fill

    def heading(text, size=13):
        if sheet.max_row > 1:
            sheet.append([])
        sheet.append([text])
        sheet.cell(sheet.max_row, 1).font = Font(name=FONT, bold=True, size=size, color="1F3864")

    def merge(first, last):
        sheet.merge_cells(start_row=sheet.max_row, start_column=first, end_row=sheet.max_row, end_column=last)

    def add_table(table: pd.DataFrame):
        numbers = [i for i, name in enumerate(table.columns) if pd.api.types.is_numeric_dtype(table[name])]
        add(list(table.columns), numbers, bold=True, fill=TABLE_HEADER)
        # Set by hand, because Excel does not always make a row tall enough for wrapped text.
        lines = [len(wrap(name, width - 3)) for name, width in zip(table.columns, COLUMN_WIDTHS)]
        sheet.row_dimensions[sheet.max_row].height = LINE_HEIGHT * max(lines)
        for row in table.itertuples(index=False, name=None):
            add([value if isinstance(value, str) else int(value) for value in row], numbers)

    sheet["A1"] = "Data cleaning summary"
    sheet["A1"].font = Font(name=FONT, bold=True, size=16, color="1F3864")
    heading("Result")
    add(["", "Count", "Details in", "", ""], [1], bold=True, fill=TABLE_HEADER)
    for label, count, place in data.totals:
        add([label, count, places[place]], [1], bold=label == "Clean rows")
        if link and place != "input":
            cell = sheet.cell(sheet.max_row, 3)
            cell.hyperlink = Hyperlink(ref=cell.coordinate, location=f"'{places[place]}'!A1")
            cell.font = Font(name=FONT, bold=label == "Clean rows", underline="single", color="0563C1")
        merge(3, 5)
    heading("Rows by source")
    add_table(data.sources)
    heading("Columns")
    add_table(data.columns)
    heading("Notes")
    notes = list(data.notes)
    if link:
        notes.append("The Row sources sheet says which file and row each clean row came from. It matches the "
                     "Clean data sheet as delivered, before any sorting.")
    for note in notes:
        add([note])
        merge(1, len(COLUMN_WIDTHS))
        sheet.row_dimensions[sheet.max_row].height = LINE_HEIGHT * len(wrap(note, NOTE_LINE))

    sheet.page_setup.orientation = "landscape"
    sheet.page_setup.paperSize = sheet.PAPERSIZE_A4
    sheet.page_setup.fitToWidth = 1
    # One page, unless there are so many sources that the text would become unreadable.
    sheet.page_setup.fitToHeight = 1 if sheet.max_row <= 60 else 0
    sheet.sheet_properties.pageSetUpPr.fitToPage = True
    sheet.page_margins = PageMargins(left=0.5, right=0.5, top=0.5, bottom=0.5)
