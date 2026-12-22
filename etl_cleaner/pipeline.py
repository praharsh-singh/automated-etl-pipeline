"""Run the steps in order and check that no row was lost."""
import sys
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

from .errors import PipelineError
from .extract import extract
from .load import write_csv
from .settings import Settings
from .transform import parse, trim
from .validate import split_rows


@dataclass
class Result:
    clean: pd.DataFrame
    rejected: pd.DataFrame
    duplicates: pd.DataFrame
    rows_read: int
    rows_per_file: dict
    ignored: list


def clean_folder(settings: Settings, base: Path) -> Result:
    """Read, clean and split. Writes nothing."""
    raw, info = extract(base / settings.input_folder, settings)
    trimmed = trim(raw, settings)
    typed, problems = parse(trimmed, settings)
    clean, rejected, duplicates = split_rows(raw, trimmed, typed, problems, settings)

    accounted = len(clean) + len(rejected) + len(duplicates)
    if accounted != len(raw):
        raise PipelineError(f"Internal check failed: {len(raw)} rows read but {accounted} accounted for")
    return Result(clean, rejected, duplicates, len(raw), info["rows_per_file"], info["ignored"])


def run(settings: Settings, base: Path = Path(".")) -> int:
    """Run the pipeline and return the exit code: 0 finished, 1 stopped with nothing written."""
    try:
        result = clean_folder(settings, base)
    except PipelineError as error:
        print(f"STOPPED: {error}", file=sys.stderr)
        print("Nothing was written. Any output files already here are from an earlier run.", file=sys.stderr)
        return 1

    write_csv(result.clean, base / settings.clean_file)
    write_csv(result.rejected, base / settings.rejected_file)

    for name, count in result.rows_per_file.items():
        print(f"Read {name}: {count} rows")
    for name in result.ignored:
        print(f"NOT READ (only CSV is supported so far): {name}")
    print(f"Rows read:                {result.rows_read}")
    print(f"Exact duplicates removed: {len(result.duplicates)}")
    print(f"Rows rejected:            {len(result.rejected)}  -> {settings.rejected_file}")
    print(f"Clean rows:               {len(result.clean)}  -> {settings.clean_file}")
    return 0
