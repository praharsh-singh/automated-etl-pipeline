"""What a job needs to know: columns, types, rules and file names.

The values come from a settings file such as pipeline.yaml, read by config.py. No module
contains the column names of any dataset.
"""
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .values import DEFAULT_STYLE

TEXT = "text"
WHOLE = "whole number"
DECIMAL = "decimal number"
DATE = "date"

# Columns that the tool adds to its tables. A client's column with one of these names would
# be overwritten.
SOURCE_FILE, SOURCE_ROW, REASON = "source_file", "source_row", "reason"
OWN_COLUMNS = (SOURCE_FILE, SOURCE_ROW, REASON)


@dataclass(frozen=True)
class Column:
    name: str
    type: str = TEXT
    # A blank in a required column sends the row to the rejected file.
    # A blank in any other column is kept as a blank.
    required: bool = False
    # Other headings that mean this column, such as "Qty" for "Quantity".
    also_called: tuple[str, ...] = ()

    # Numbers: signs that may be written with the number, and how it is written.
    currency: tuple[str, ...] = ()
    written_as: str = DEFAULT_STYLE
    # Dates: "day first" or "month first" for dates like 03/04/2024. None rejects those.
    order: str | None = None
    # Text: one spelling for several, as (spelling, (variants...)), and one letter case.
    same_as: tuple[tuple[str, tuple[str, ...]], ...] = ()
    letter_case: str | None = None

    # What is usual. A value outside these is kept and listed for review, because it may be
    # real, like a refund. With reject_unusual the row is rejected instead.
    min: float | datetime | None = None
    max: float | datetime | None = None
    allowed: tuple[str, ...] = ()
    pattern: str | None = None
    reject_unusual: bool = False


def header_key(header: str) -> str:
    """Reduce a heading to what identifies it: letter case and extra spaces do not count."""
    return " ".join(header.split()).casefold()


@dataclass(frozen=True)
class Settings:
    columns: tuple[Column, ...]
    # Set this only when every row has its own ID, such as a transaction number. An
    # invoice number that covers several lines is not a row ID: leave it as None.
    #
    # With an ID column, identical rows are true duplicates and all but one are removed.
    # Without one, rows repeated in another file are removed, but rows repeated inside the
    # same file may be genuine, so they are kept and listed in the review file.
    id_column: str | None = None
    # Two valid rows with the same ID but different values: True sends all of them to the
    # rejected file, False keeps them all and lists them in the review file.
    reject_id_conflicts: bool = True
    # Only used without an ID column: True also removes repeats inside the same file.
    remove_repeats_within_file: bool = False
    # False stops the run if any file has a problem. True leaves that file out, says so,
    # and ends with exit code 2.
    skip_bad_files: bool = False
    input_folder: str = "input_files"
    # The workbook to hand over: a summary, the clean data and every list, one per sheet.
    workbook_file: str = "cleaned_data.xlsx"
    # True also writes the lists as separate plain files, for loading into other software.
    # This happens by itself when the data does not fit in the workbook.
    separate_files: bool = False
    # Names of the separate files. The ending, .csv or .xlsx, decides the type.
    clean_file: str = "clean_data.csv"
    rejected_file: str = "rejected.csv"
    changes_file: str = "changes.csv"
    review_file: str = "review.csv"
    log_file: str = "etl_run.log"

    def __post_init__(self):
        names = self.column_names
        for name in names:
            if not name.strip():
                raise ValueError("a column has no name")
            if name in OWN_COLUMNS:
                raise ValueError(f"the tool adds its own column {name!r}; choose another name for yours and "
                                 f"put {name!r} under 'also_called'")
        meanings: dict[str, str] = {}
        for column in self.columns:
            for heading in (column.name, *column.also_called):
                other = meanings.setdefault(header_key(heading), column.name)
                if other != column.name or heading == column.name and names.count(heading) > 1:
                    raise ValueError(f"the heading {heading!r} is used for two columns")
        for column in self.columns:
            if column.type not in (TEXT, WHOLE, DECIMAL, DATE):
                raise ValueError(f"unknown type {column.type!r} for {column.name!r}")
        if self.id_column is not None:
            if self.id_column not in names:
                raise ValueError(f"the row ID {self.id_column!r} is not one of the columns")
            if not self.columns[names.index(self.id_column)].required:
                raise ValueError(f"the row ID {self.id_column!r} must be a required column")
        data_files = [self.clean_file, self.rejected_file, self.changes_file, self.review_file]
        for name in data_files:
            if not name.endswith((".csv", ".xlsx")):
                raise ValueError(f"{name!r} must end in .csv or .xlsx")
        if not self.workbook_file.endswith(".xlsx"):
            raise ValueError(f"{self.workbook_file!r} must end in .xlsx")
        outputs = [*data_files, self.workbook_file, self.log_file]
        if len(set(outputs)) != len(outputs):
            raise ValueError("two output files have the same name")
        # Otherwise the next run would read its own results as new input.
        for name in outputs:
            if Path(name).parent == Path(self.input_folder):
                raise ValueError(f"{name!r} would be written into the input folder; choose another folder")

    @property
    def column_names(self) -> list[str]:
        return [column.name for column in self.columns]

    @property
    def headings(self) -> dict[str, str]:
        """Every accepted heading, reduced with header_key, and the column it means."""
        return {header_key(h): c.name for c in self.columns for h in (c.name, *c.also_called)}

