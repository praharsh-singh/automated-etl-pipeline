"""Readers: turn one file of any supported type into tables of text.

Every value becomes text, so the later steps treat all file types the same way.
A reader either returns the whole file or raises PipelineError; it never drops data quietly.
"""
import codecs
import csv
import io
import json
import re
import zipfile
from dataclasses import dataclass, field
from datetime import date, datetime, time
from decimal import Decimal
from pathlib import Path

import openpyxl
import xlrd

from .errors import PipelineError
from .settings import header_key

DELIMITERS = [",", ";", "\t", "|"]


@dataclass
class Table:
    """One CSV or JSON file, or one sheet of a workbook."""
    name: str
    header: list[str]
    rows: list[tuple[int, list[str]]]  # (row number in the file, cells)
    header_row: int = 1                # 0 when the file has no header row (JSON)
    hint: str = ""                     # added to error messages about this table
    empty_sheets: list[str] = field(default_factory=list)


# --- CSV, TSV and TXT --------------------------------------------------------

def text_encoding(path: Path) -> str:
    """UTF-8, or UTF-16 when the file says so (Excel's "Unicode Text" export does)."""
    with open(path, "rb") as handle:
        start = handle.read(2)
    return "utf-16" if start in (codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE) else "utf-8-sig"


def read_delimited(path: Path, expected: set[str]) -> list[Table]:
    """The separator is the one that makes the first row contain the most expected headers."""
    encoding = text_encoding(path)

    def first_row(delimiter: str) -> list[str]:
        with open(path, newline="", encoding=encoding) as handle:
            return next(csv.reader(handle, delimiter=delimiter), [])

    delimiter = max(DELIMITERS, key=lambda d: len({header_key(h) for h in first_row(d)} & expected))
    with open(path, newline="", encoding=encoding) as handle:
        rows = list(enumerate(csv.reader(handle, delimiter=delimiter), start=1))
    if not rows or not any(cell.strip() for cell in rows[0][1]):
        raise PipelineError(f"{path.name}: the first row is empty, expected column headers")
    header = rows[0][1]
    body = [(number, cells) for number, cells in rows[1:] if any(c.strip() for c in cells)]
    for number, cells in body:
        if len(cells) != len(header):
            raise PipelineError(
                f"{path.name}: row {number} has {len(cells)} values but the header has {len(header)}"
            )
    return [Table(path.name, header, body)]


# --- Excel -------------------------------------------------------------------

class RealNumber(str):
    """The text of a cell that holds a real number, as opposed to a number typed as text."""


def excel_text(value, number_format: str = "") -> str:
    """The text of one Excel value.

    Numbers use 15 significant digits, which is all that Excel shows: a stored
    0.30000000000000004 reads as 0.3. A number shown with leading zeros through a format
    such as 00000 keeps those zeros, because that is the ID the reader sees.
    """
    if value is None:
        return ""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, float):
        text = format(Decimal(format(value, ".15g")), "f")
        if not value.is_integer() or abs(value) >= 1e15:
            return RealNumber(text)
        value = int(value)
    if isinstance(value, int):
        zeros = len(number_format) if number_format and set(number_format) == {"0"} else 0
        return RealNumber(str(value).zfill(zeros))
    if isinstance(value, datetime):
        return value.date().isoformat() if value.time() == time(0) else value.isoformat(sep=" ")
    if isinstance(value, (date, time)):
        return value.isoformat()
    return str(value)


def sheet_table(name: str, rows, hint: str = "") -> Table | None:
    """Build a table from numbered rows of text. Excel leaves out empty cells at the end of a row."""
    rows = iter(rows)
    first, header = next(rows, (1, []))
    body = [(number, cells) for number, cells in rows if any(c.strip() for c in cells)]
    if not any(c.strip() for c in header):
        if not body:
            return None
        raise PipelineError(f"{name}: the first row is empty, expected column headers{hint}")
    width = max([len(header)] + [len(cells) for _, cells in body])
    header = header + [""] * (width - len(header))
    return Table(name, header, [(n, c + [""] * (width - len(c))) for n, c in body], first, hint)


# A formula cell without a saved result: <c ...><f>...</f></c>, with or without an empty <v>.
UNSAVED_FORMULA = re.compile(
    rb"<c\b([^>]*)>\s*<f\b[^>]*(?:/>|>[^<]*</f>)\s*(?:<v\s*/>|<v>\s*</v>)?\s*</c>"
)


def has_unsaved_formulas(archive: zipfile.ZipFile, sheet_path: str) -> bool:
    """Programs that create workbooks often store formulas without results.

    Those cells would read as blank. Text formulas (t="str") may really be empty.
    """
    with archive.open(sheet_path) as handle:
        tail = b""
        while chunk := handle.read(1 << 20):
            if b"<f>" in tail + chunk or b"<f " in tail + chunk:
                break
            tail = chunk[-3:]
        else:
            return False
    data = archive.read(sheet_path)
    return any(b't="str"' not in match.group(1) for match in UNSAVED_FORMULA.finditer(data))


def read_xlsx(path: Path, expected: set[str]) -> list[Table]:
    tables, empty = [], []
    with zipfile.ZipFile(path) as archive:
        book = openpyxl.load_workbook(path, read_only=True, data_only=True)
        try:
            for sheet in book.worksheets:
                name = f"{path.name} [{sheet.title}]"
                hint = "" if sheet.sheet_state == "visible" else " (this sheet is hidden)"
                if has_unsaved_formulas(archive, sheet._worksheet_path):
                    raise PipelineError(
                        f"{name}: has formulas without saved results; open the file in Excel, "
                        f"save it and run again{hint}")
                # Some programs record a wrong sheet size, which would cut rows off.
                sheet.reset_dimensions()
                rows = (
                    (number, [
                        excel_text(c.value, c.number_format if isinstance(c.value, (int, float)) else "")
                        for c in cells])
                    for number, cells in enumerate(sheet.iter_rows(), start=1)
                )
                table = sheet_table(name, rows, hint)
                if table is None:
                    empty.append(name)
                else:
                    tables.append(table)
        finally:
            book.close()
    return finish_workbook(path, tables, empty)


def read_xls(path: Path, expected: set[str]) -> list[Table]:
    tables, empty = [], []
    # xlrd prints warnings about odd files unless it is given somewhere else to put them.
    with xlrd.open_workbook(path, formatting_info=True, logfile=io.StringIO()) as book:
        def text(cell) -> str:
            if cell.ctype == xlrd.XL_CELL_DATE:
                return excel_text(xlrd.xldate_as_datetime(cell.value, book.datemode))
            if cell.ctype == xlrd.XL_CELL_BOOLEAN:
                return excel_text(bool(cell.value))
            if cell.ctype == xlrd.XL_CELL_ERROR:
                return xlrd.error_text_from_code.get(cell.value, "#ERROR")
            if cell.ctype == xlrd.XL_CELL_NUMBER:
                return excel_text(cell.value, book.format_map[book.xf_list[cell.xf_index].format_key].format_str)
            return str(cell.value)

        for sheet in book.sheets():
            name = f"{path.name} [{sheet.name}]"
            rows = ((i + 1, [text(cell) for cell in sheet.row(i)]) for i in range(sheet.nrows))
            table = sheet_table(name, rows, "" if sheet.visibility == 0 else " (this sheet is hidden)")
            if table is None:
                empty.append(name)
            else:
                tables.append(table)
    return finish_workbook(path, tables, empty)


def finish_workbook(path: Path, tables: list[Table], empty: list[str]) -> list[Table]:
    if not tables:
        raise PipelineError(f"{path.name}: has no sheet with data")
    tables[0].empty_sheets = empty
    return tables


# --- JSON --------------------------------------------------------------------

def unique_keys(pairs: list[tuple]) -> dict:
    keys = [key for key, _ in pairs]
    if len(set(keys)) != len(keys):
        repeated = next(key for key in keys if keys.count(key) > 1)
        raise ValueError(f"'{repeated}' appears twice in one record")
    return dict(pairs)


def parse_json(text: str):
    """Numbers stay as the text in the file, so 10.50 is not turned into 10.5."""
    return json.loads(text, parse_int=RealNumber, parse_float=RealNumber, parse_constant=str, object_pairs_hook=unique_keys)


def read_json(path: Path, expected: set[str]) -> list[Table]:
    """A list of records, or an object holding exactly one such list, such as {"orders": [...]}."""
    data = parse_json(path.read_text(encoding=text_encoding(path)))
    if isinstance(data, dict):
        lists = [value for value in data.values() if isinstance(value, list)]
        if len(lists) != 1:
            raise PipelineError(f"{path.name}: expected one list of records, found {len(lists)}")
        data = lists[0]
    if not isinstance(data, list):
        raise PipelineError(f"{path.name}: expected a list of records")
    return [records_table(path.name, list(enumerate(data, start=1)))]


def read_json_lines(path: Path, expected: set[str]) -> list[Table]:
    """One record per line."""
    records = []
    with open(path, encoding=text_encoding(path)) as handle:
        for number, line in enumerate(handle, start=1):
            if line.strip():
                try:
                    records.append((number, parse_json(line)))
                except ValueError as error:
                    raise PipelineError(f"{path.name}: line {number} is not valid JSON ({error})") from error
    return [records_table(path.name, records)]


def records_table(name: str, records: list[tuple[int, dict]]) -> Table:
    if not records:
        raise PipelineError(f"{name}: has no records")
    header: dict[str, None] = {}
    for number, record in records:
        if not isinstance(record, dict):
            raise PipelineError(f"{name}: record {number} is not a set of named values")
        for key, value in record.items():
            if isinstance(value, (dict, list)):
                raise PipelineError(f"{name}: record {number} has nested data in '{key}'")
            header[key] = None

    def text(value) -> str:
        if value is None:
            return ""
        return str(value).lower() if isinstance(value, bool) else value

    rows = [(number, [text(record.get(key)) for key in header]) for number, record in records]
    rows = [(number, cells) for number, cells in rows if any(c.strip() for c in cells)]
    return Table(name, list(header), rows, header_row=0)


# --- choosing a reader -------------------------------------------------------

READERS = {
    ".csv": read_delimited, ".tsv": read_delimited, ".txt": read_delimited,
    ".xlsx": read_xlsx, ".xlsm": read_xlsx, ".xls": read_xls,
    ".json": read_json, ".jsonl": read_json_lines, ".ndjson": read_json_lines,
}


def read_file(path: Path, expected: set[str]) -> list[Table]:
    """Read one file. Any failure becomes a message that names the file."""
    try:
        return READERS[path.suffix.lower()](path, expected)
    except PipelineError:
        raise
    except UnicodeError as error:
        raise PipelineError(
            f"{path.name}: is not UTF-8 text; in Excel, save it as 'CSV UTF-8' ({error})") from error
    except json.JSONDecodeError as error:
        raise PipelineError(f"{path.name}: is not valid JSON ({error})") from error
    except (zipfile.BadZipFile, xlrd.XLRDError) as error:
        raise PipelineError(
            f"{path.name}: is not a readable Excel file; it may be damaged, password-protected "
            f"or a different file type ({error})") from error
    except Exception as error:
        # Damaged files make the Excel libraries fail in many ways; each must name the file.
        raise PipelineError(f"{path.name}: cannot be read ({type(error).__name__}: {error})") from error
