"""Run the steps in order and check that no row was lost."""
import platform
import sys
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

from .changes import build_change_log
from .errors import PipelineError
from .extract import extract
from .load import write_all
from .runlog import log, run_logging
from .settings import Settings
from .transform import output_text, parse, trim
from .validate import REASON, split_rows

FINISHED, STOPPED, FINISHED_WITH_SKIPPED_FILES = 0, 1, 2


@dataclass
class Result:
    clean: pd.DataFrame       # with real number types, for calculations
    clean_text: pd.DataFrame  # exactly what is written to the clean file
    rejected: pd.DataFrame
    review: pd.DataFrame
    changes: pd.DataFrame
    rows_read: int
    duplicates_removed: int
    cells_changed: int
    rows_per_file: dict[str, int]
    skipped: list[str]
    ignored: list[str]


def clean_folder(settings: Settings, base: Path) -> Result:
    """Read, clean and split. Writes nothing."""
    source = extract(base / settings.input_folder, settings)
    raw = source.table
    trimmed = trim(raw, settings)
    typed, problems = parse(trimmed, settings)
    split = split_rows(raw, trimmed, typed, problems, settings)

    placed = split.clean.append([split.rejected.index, split.removed.index])
    if len(placed) != len(raw) or not placed.is_unique:
        raise PipelineError(f"Internal check failed: {len(raw)} rows read but {len(placed)} accounted for")

    text = output_text(trimmed, typed, settings)
    changes = build_change_log(
        raw, trimmed, text, split.clean, split.removed, source.header_changes, settings
    )
    return Result(
        clean=typed.loc[split.clean],
        clean_text=text.loc[split.clean],
        rejected=raw.loc[split.rejected.index].assign(**{REASON: split.rejected}),
        review=text.loc[split.review.index].assign(**{REASON: split.review}),
        changes=changes,
        rows_read=len(raw),
        duplicates_removed=len(split.removed),
        cells_changed=len(changes) - len(split.removed) - len(source.header_changes),
        rows_per_file=source.rows_per_file,
        skipped=source.skipped,
        ignored=source.ignored,
    )


def report(result: Result, settings: Settings) -> None:
    for name, count in result.rows_per_file.items():
        log.info("Read %s: %d rows", name, count)
    log.info("Rows read:                %d", result.rows_read)
    log.info("Exact duplicates removed: %d  -> %s", result.duplicates_removed, settings.changes_file)
    log.info("Rows rejected:            %d  -> %s", len(result.rejected), settings.rejected_file)
    log.info("Clean rows:               %d  -> %s", len(result.clean), settings.clean_file)
    log.info("Cells changed:            %d  -> %s", result.cells_changed, settings.changes_file)
    log.info("Clean rows to review:     %d  -> %s", len(result.review), settings.review_file)
    for name in result.ignored:
        log.warning("NOT READ (only CSV is supported so far): %s", name)
    for problem in result.skipped:
        log.warning("SKIPPED %s", problem)


def run(settings: Settings, base: Path = Path(".")) -> int:
    """Run the pipeline and return the exit code.

    0  finished
    1  stopped, output files not touched
    2  finished, but at least one file was left out (only with skip_bad_files)
    """
    try:
        with run_logging(base / settings.log_file):
            return _run(settings, base)
    except OSError as error:
        print(f"STOPPED: {settings.log_file} cannot be written ({error.strerror or error})", file=sys.stderr)
        return STOPPED


def _run(settings: Settings, base: Path) -> int:
    log.debug("Run started in %s (Python %s, pandas %s)", base.resolve(), platform.python_version(), pd.__version__)
    try:
        result = clean_folder(settings, base)
        write_all({
            base / settings.clean_file: result.clean_text,
            base / settings.rejected_file: result.rejected,
            base / settings.changes_file: result.changes,
            base / settings.review_file: result.review,
        })
    except PipelineError as error:
        log.error("STOPPED: %s", error)
    except Exception as error:
        log.error("STOPPED: unexpected %s: %s (details in %s)", type(error).__name__, error, settings.log_file)
        log.debug("Details", exc_info=True)
    else:
        report(result, settings)
        code = FINISHED_WITH_SKIPPED_FILES if result.skipped else FINISHED
        log.debug("Run finished with exit code %d", code)
        return code
    log.error("No output was written. Any output files already here are from an earlier run.")
    return STOPPED
