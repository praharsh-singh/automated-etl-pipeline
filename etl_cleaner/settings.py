"""The one place that describes the data: columns, types and file locations.

To clean a different dataset, change the settings here. The other modules
contain no column names.
"""
from dataclasses import dataclass

TEXT = "text"
WHOLE = "whole number"
DECIMAL = "decimal number"


@dataclass(frozen=True)
class Column:
    name: str
    type: str = TEXT
    # A blank in a required column sends the row to the rejected file.
    # A blank in any other column is kept as a blank.
    required: bool = False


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
    input_folder: str = "raw_corporate_reports"
    # The workbook to hand over: a summary, the clean data and every list, one per sheet.
    workbook_file: str = "cleaned_data.xlsx"
    # True also writes the lists as separate plain files, for loading into other software.
    # This happens by itself when the data does not fit in the workbook.
    separate_files: bool = False
    # Names of the separate files. The ending, .csv or .xlsx, decides the type.
    clean_file: str = "production_cleaned_sales_data.csv"
    rejected_file: str = "rejected.csv"
    changes_file: str = "changes.csv"
    review_file: str = "review.csv"
    log_file: str = "etl_run.log"

    def __post_init__(self):
        names = self.column_names
        if len(set(names)) != len(names):
            raise ValueError("settings: two columns have the same name")
        for column in self.columns:
            if column.type not in (TEXT, WHOLE, DECIMAL):
                raise ValueError(f"settings: unknown type {column.type!r} for {column.name!r}")
        if self.id_column is not None:
            if self.id_column not in names:
                raise ValueError(f"settings: id_column {self.id_column!r} is not in columns")
            if not self.columns[names.index(self.id_column)].required:
                raise ValueError(f"settings: id_column {self.id_column!r} must be a required column")
        data_files = [self.clean_file, self.rejected_file, self.changes_file, self.review_file]
        for name in data_files:
            if not name.endswith((".csv", ".xlsx")):
                raise ValueError(f"settings: {name!r} must end in .csv or .xlsx")
        if not self.workbook_file.endswith(".xlsx"):
            raise ValueError(f"settings: {self.workbook_file!r} must end in .xlsx")
        outputs = [*data_files, self.workbook_file, self.log_file]
        if len(set(outputs)) != len(outputs):
            raise ValueError("settings: two output files have the same name")

    @property
    def column_names(self) -> list[str]:
        return [column.name for column in self.columns]


SALES = Settings(
    columns=(
        Column("Transaction ID", TEXT, required=True),
        Column("Product Name", TEXT),
        Column("Category", TEXT),
        Column("Quantity Ordered", WHOLE, required=True),
        Column("Unit Price", DECIMAL, required=True),
    ),
    id_column="Transaction ID",
    separate_files=True,
)
