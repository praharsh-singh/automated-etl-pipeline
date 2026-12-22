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
    # Optional: the column that identifies one row. It is used only to tell the
    # reader when a rejected row has a valid copy in the clean file.
    id_column: str | None = None
    input_folder: str = "raw_corporate_reports"
    clean_file: str = "production_cleaned_sales_data.csv"
    rejected_file: str = "rejected.csv"

    def __post_init__(self):
        names = self.column_names
        if len(set(names)) != len(names):
            raise ValueError("settings: two columns have the same name")
        for column in self.columns:
            if column.type not in (TEXT, WHOLE, DECIMAL):
                raise ValueError(f"settings: unknown type {column.type!r} for {column.name!r}")
        if self.id_column is not None and self.id_column not in names:
            raise ValueError(f"settings: id_column {self.id_column!r} is not in columns")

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
)
