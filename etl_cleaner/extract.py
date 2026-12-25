"""Extract: read every file, check its columns and stack the rows with a record of origin."""
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

from .errors import PipelineError
from .readers import READERS, RealNumber, Table, read_file
from .settings import SOURCE_FILE, SOURCE_ROW, Settings, header_key
from .values import NUMBER_STYLES


@dataclass
class Extracted:
    table: pd.DataFrame
    # For columns written like 1.234,56: True where the cell held a real number, not text
    real_numbers: pd.DataFrame
    # Rows per source. A source is a file, or one sheet of a workbook: "sales.xlsx [2024]".
    rows_per_source: dict[str, int]
    # (source, row, header as written, clean header) for every header that was changed
    header_changes: list[tuple[str, int, str, str]]
    skipped: list[str]
    not_read: list[str]


def find_files(folder: Path) -> tuple[list[Path], list[Path]]:
    """Return the supported files in name order, and the visible files that will not be read."""
    if not folder.is_dir():
        raise PipelineError(f"Input folder not found: {folder}")
    # Names starting with ~$ are lock files that Excel makes while a workbook is open.
    visible = sorted(p for p in folder.iterdir() if p.is_file() and not p.name.startswith((".", "~$")))
    files = [p for p in visible if p.suffix.lower() in READERS]
    others = [p for p in visible if p.suffix.lower() not in READERS]
    if not files:
        extra = f" (not supported: {', '.join(p.name for p in others)})" if others else ""
        raise PipelineError(f"No files to read in {folder}{extra}. Supported types: {', '.join(READERS)}")
    return files, others


def drop_blank_columns(table: Table) -> list[str]:
    """Remove columns with no header and no data. Return a problem for each one that has data."""
    problems, keep = [], []
    for position, header in enumerate(table.header):
        if header.strip():
            keep.append(position)
        elif any(cells[position].strip() for _, cells in table.rows):
            problems.append(f"column {position + 1} has data but no header")
    if len(keep) < len(table.header):
        table.header = [table.header[i] for i in keep]
        table.rows = [(number, [cells[i] for i in keep]) for number, cells in table.rows]
    return problems


def header_problems(header: list[str], settings: Settings) -> list[str]:
    """Compare one table's headers with the expected columns."""
    headings = settings.headings
    meant = [headings.get(header_key(h)) for h in header]
    problems = [f"missing column '{name}'" for name in settings.column_names if name not in meant]
    problems += [f"unexpected column '{h.strip()}'" for h, name in zip(header, meant) if name is None]
    for name in settings.column_names:
        found = [h.strip() for h, m in zip(header, meant) if m == name]
        if len(found) > 1:
            same = len({header_key(h) for h in found}) == 1
            problems.append(f"column '{name}' appears more than once" + ("" if same else f": {', '.join(found)}"))
    return problems


def extract(folder: Path, settings: Settings) -> Extracted:
    """Read all files into one table of text.

    Every file is checked before stopping, so one run reports all the problems.
    """
    files, others = find_files(folder)
    expected = settings.headings
    comma_columns = [c.name for c in settings.columns if NUMBER_STYLES[c.written_as][2] == ","]
    frames, real, problems, rows_per_source, header_changes, not_read = [], [], [], {}, [], [p.name for p in others]

    for path in files:
        try:
            tables = read_file(path, set(expected))
        except PipelineError as error:
            problems.append(str(error))
            continue
        for table in tables:
            not_read += [f"{name} (empty sheet)" for name in table.empty_sheets]
            found = drop_blank_columns(table) + header_problems(table.header, settings)
            if found:
                problems.append(f"{table.name}: {', '.join(found)}{table.hint}")
                continue
            clean_header = [expected[header_key(h)] for h in table.header]
            header_changes += [
                (table.name, table.header_row, h, c) for h, c in zip(table.header, clean_header) if h != c]
            frame = pd.DataFrame([cells for _, cells in table.rows], columns=clean_header, dtype=str)
            frame = frame[settings.column_names]
            frame[SOURCE_FILE] = table.name
            # The type is stated because a table with no rows would otherwise turn 2 into 2.0.
            frame[SOURCE_ROW] = pd.Series([number for number, _ in table.rows], dtype="int64")
            frames.append(frame)
            positions = {name: clean_header.index(name) for name in comma_columns}
            real.append(pd.DataFrame(
                {name: [isinstance(cells[i], RealNumber) for _, cells in table.rows]
                 for name, i in positions.items()}, index=range(len(table.rows)), dtype=bool))
            rows_per_source[table.name] = len(table.rows)

    if problems and not (settings.skip_bad_files and frames):
        text = "These files need fixing first:\n" + "\n".join(f"  - {p}" for p in problems)
        if any("missing column" in p and "unexpected column" in p for p in problems):
            text += ("\nIf an unexpected column is a missing one under another name, add that name to "
                     "'also_called' for the column in the settings file.")
        raise PipelineError(text)

    return Extracted(pd.concat(frames, ignore_index=True), pd.concat(real, ignore_index=True), rows_per_source, header_changes, problems, not_read)
