"""Extract: read every file as text, with clean headers and a record of origin."""
import csv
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


def extract(folder: Path, settings: Settings) -> tuple[pd.DataFrame, dict]:
    """Read all files into one table of text. Stop if any file is unreadable or does not match."""
    files, ignored = find_files(folder)
    expected = {header_key(name): name for name in settings.column_names}
    tables, problems, rows_per_file = [], [], {}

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
        table = pd.DataFrame(
            [cells for _, cells in body],
            columns=[expected[header_key(h)] for h in header],
            dtype=str,
        )[settings.column_names]
        table[SOURCE_FILE] = path.name
        table[SOURCE_ROW] = [number for number, _ in body]
        tables.append(table)
        rows_per_file[path.name] = len(body)

    if problems:
        raise PipelineError("These files need fixing first:\n" + "\n".join(f"  - {p}" for p in problems))

    combined = pd.concat(tables, ignore_index=True)
    return combined, {"rows_per_file": rows_per_file, "ignored": [p.name for p in ignored]}
