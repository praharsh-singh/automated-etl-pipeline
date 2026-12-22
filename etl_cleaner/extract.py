"""Extract: read every file as text, with clean headers and a record of origin."""
import csv
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

from .errors import PipelineError
from .settings import Settings

SOURCE_FILE = "source_file"
SOURCE_ROW = "source_row"


def header_key(header: str) -> str:
    """Reduce a header to what identifies it: letter case and extra spaces do not count."""
    return " ".join(header.split()).casefold()


def find_files(folder: Path) -> tuple[list[Path], list[Path]]:
    """Return the CSV files in name order, and the visible files that will not be read."""
    if not folder.is_dir():
        raise PipelineError(f"Input folder not found: {folder}")
    visible = sorted(p for p in folder.iterdir() if p.is_file() and not p.name.startswith("."))
    files = [p for p in visible if p.suffix.lower() == ".csv"]
    ignored = [p for p in visible if p.suffix.lower() != ".csv"]
    if not files:
        extra = f" (not readable yet: {', '.join(p.name for p in ignored)})" if ignored else ""
        raise PipelineError(f"No CSV files found in {folder}{extra}")
    return files, ignored


def read_csv_as_text(path: Path) -> tuple[list[str], list[tuple[int, list[str]]]]:
    """Return the header and (row number, cells) pairs, with every cell exactly as written.

    Row numbers match a spreadsheet: the header is row 1 and blank lines are counted.
    """
    try:
        with open(path, newline="", encoding="utf-8-sig") as handle:
            rows = list(enumerate(csv.reader(handle), start=1))
    except (UnicodeDecodeError, csv.Error, OSError) as error:
        raise PipelineError(f"{path.name}: cannot be read as a UTF-8 CSV file ({error})") from error

    if not rows or not any(cell.strip() for cell in rows[0][1]):
        raise PipelineError(f"{path.name}: the first row is empty, expected column headers")

    header = rows[0][1]
    body = [(number, cells) for number, cells in rows[1:] if any(c.strip() for c in cells)]
    for number, cells in body:
        if len(cells) != len(header):
            raise PipelineError(
                f"{path.name}: row {number} has {len(cells)} values but the header has {len(header)}"
            )
    return header, body


def header_problems(header: list[str], settings: Settings) -> list[str]:
    """Compare one file's headers with the expected columns."""
    expected = {header_key(name): name for name in settings.column_names}
    keys = [header_key(h) for h in header]
    problems = [f"missing column '{name}'" for key, name in expected.items() if key not in keys]
    problems += [f"unexpected column '{h.strip()}'" for h, k in zip(header, keys) if k not in expected]
    problems += [f"column '{name}' appears more than once" for k, name in expected.items() if keys.count(k) > 1]
    return problems


@dataclass
class Extracted:
    table: pd.DataFrame
    rows_per_file: dict[str, int]
    # (file, header as written, clean header) for every header that was changed
    header_changes: list[tuple[str, str, str]]
    skipped: list[str]
    ignored: list[str]


def extract(folder: Path, settings: Settings) -> Extracted:
    """Read all files into one table of text.

    Every file is checked before stopping, so one run reports all the problems.
    """
    files, ignored = find_files(folder)
    expected = {header_key(name): name for name in settings.column_names}
    tables, problems, rows_per_file, header_changes = [], [], {}, []

    for path in files:
        try:
            header, body = read_csv_as_text(path)
        except PipelineError as error:
            problems.append(str(error))
            continue
        found = header_problems(header, settings)
        if found:
            problems.append(f"{path.name}: {', '.join(found)}")
            continue
        clean_header = [expected[header_key(h)] for h in header]
        header_changes += [(path.name, h, c) for h, c in zip(header, clean_header) if h != c]
        table = pd.DataFrame([cells for _, cells in body], columns=clean_header, dtype=str)
        table = table[settings.column_names]
        table[SOURCE_FILE] = path.name
        # The type is stated because a file with no rows would otherwise turn 2 into 2.0.
        table[SOURCE_ROW] = pd.Series([number for number, _ in body], dtype="int64")
        tables.append(table)
        rows_per_file[path.name] = len(body)

    if problems and not (settings.skip_bad_files and tables):
        raise PipelineError("These files need fixing first:\n" + "\n".join(f"  - {p}" for p in problems))

    combined = pd.concat(tables, ignore_index=True)
    return Extracted(combined, rows_per_file, header_changes, problems, [p.name for p in ignored])
