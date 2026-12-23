"""Load: write all results, or none of them."""
import os
from collections.abc import Callable
from pathlib import Path

import pandas as pd
from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter
from openpyxl.utils.exceptions import IllegalCharacterError

from .errors import PipelineError

EXCEL_MAX_ROWS = 1_048_576
EXCEL_MAX_TEXT = 32_767


def write_table(table: pd.DataFrame, path: Path, file_type: str) -> None:
    """Write a table as .csv or .xlsx."""
    if file_type == ".xlsx":
        write_excel(table, path)
    else:
        table.to_csv(path, index=False, encoding="utf-8")


def write_excel(table: pd.DataFrame, path: Path) -> None:
    """Number columns become Excel numbers; everything else is stored as text.

    Stored as text, an ID such as 00123 keeps its zeros and a value starting with = is not
    run as a formula. Excel's own limits stop the run, because the alternative is losing data.
    """
    if len(table) + 1 > EXCEL_MAX_ROWS:
        raise PipelineError(
            f"{len(table)} rows do not fit in an Excel sheet (limit {EXCEL_MAX_ROWS - 1} plus the header); "
            "use a .csv file name in the settings")
    book = Workbook(write_only=True)
    sheet = book.create_sheet("Data")
    sheet.freeze_panes = "A2"

    numeric = [pd.api.types.is_numeric_dtype(table[name]) for name in table.columns]
    columns = [
        table[name].astype(object).where(table[name].notna(), None).tolist() if number
        else table[name].astype(str).tolist()
        for name, number in zip(table.columns, numeric)
    ]
    for position, (name, values, number) in enumerate(zip(table.columns, columns, numeric), start=1):
        longest = len(name) if number else max([len(name)] + [len(v) for v in values])
        if longest > EXCEL_MAX_TEXT:
            raise PipelineError(
                f"column '{name}' has a value longer than Excel allows ({EXCEL_MAX_TEXT} characters); "
                "use a .csv file name in the settings")
        sheet.column_dimensions[get_column_letter(position)].width = min(max(longest + 2, 10), 60)

    def text_cell(value: str):
        if not value.startswith("="):
            return value or None
        cell = WriteOnlyCell(sheet, value=value)
        cell.data_type = "s"
        return cell

    header = []
    for name in table.columns:
        cell = WriteOnlyCell(sheet, value=name)
        cell.font = Font(bold=True)
        header.append(cell)
    try:
        sheet.append(header)
        for row in zip(*columns):
            sheet.append([v if number else text_cell(v) for v, number in zip(row, numeric)])
        book.save(path)
    except IllegalCharacterError as error:
        raise PipelineError(
            "the data has a control character that Excel cannot store; use a .csv file name in the settings"
        ) from error


def write_all(writers: dict[Path, Callable[[Path], None]]) -> None:
    """Call each writer to create its file.

    Every file is first written in full under a temporary name. Only then are the real
    files swapped in. If any step fails, the files from the previous run are put back.
    """
    mark = f".{os.getpid()}"
    staged = {path: path.with_name(f".{path.name}{mark}.new") for path in writers}
    backups = {path: path.with_name(f".{path.name}{mark}.old") for path in writers}
    current = None
    try:
        for current, write in writers.items():
            write(staged[current])
        try:
            for current in writers:
                if current.exists():
                    os.replace(current, backups[current])
                os.replace(staged[current], current)
        except BaseException:
            for path in writers:
                if backups[path].exists():
                    os.replace(backups[path], path)
                elif not staged[path].exists():
                    path.unlink(missing_ok=True)
            raise
        # Reached only when every new file is in place, so a backup is never lost early.
        for path in backups.values():
            path.unlink(missing_ok=True)
    except OSError as error:
        raise PipelineError(f"{current.name}: cannot be written ({error.strerror or error})") from error
    except PipelineError as error:
        raise PipelineError(f"{current.name}: {error}") from error
    finally:
        for path in staged.values():
            path.unlink(missing_ok=True)
