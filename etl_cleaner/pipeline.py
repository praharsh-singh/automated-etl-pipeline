"""Run the steps in order and check that no row was lost."""
import platform
import sys
from dataclasses import dataclass
from functools import partial
from pathlib import Path

import pandas as pd

from .changes import ROW_REMOVED, build_change_log
from .errors import PipelineError
from .extract import extract
from .load import write_all, write_table
from .report import ReportData, collect, conflict_warning
from .runlog import log, run_logging
from .settings import DECIMAL, REASON, WHOLE, Settings
from .transform import parse, trim
from .validate import split_rows
from .workbook import CHANGES, CLEAN, REJECTED, REVIEW, why_data_does_not_fit, write_workbook

FINISHED, STOPPED, FINISHED_WITH_SKIPPED_FILES = 0, 1, 2


@dataclass
class Result:
    clean: pd.DataFrame       # with real number types, for Excel and calculations
    clean_text: pd.DataFrame  # the same rows as text, for CSV
    rejected: pd.DataFrame
    bad_cells: pd.DataFrame   # for each rejected row, True in the columns that are to blame
    review: pd.DataFrame
    unusual_cells: pd.DataFrame  # for each row to review, True in the columns with unusual values
    changes: pd.DataFrame
    report: ReportData
    conflicts: int            # rejected rows that share an ID with a different valid row
    rows_per_source: dict[str, int]
    skipped: list[str]
    not_read: list[str]

    @property
    def duplicates_removed(self) -> int:
        return int((self.changes["rule"] == ROW_REMOVED).sum())


def clean_folder(settings: Settings, base: Path) -> Result:
    """Read, clean and split. Writes nothing."""
    source = extract(base / settings.input_folder, settings)
    raw = source.table
    trimmed = trim(raw, settings)
    parsed = parse(trimmed, settings, source.real_numbers)
    split = split_rows(raw, parsed, settings)

    placed = split.clean.append([split.rejected.index, split.removed.index])
    if len(placed) != len(raw) or not placed.is_unique:
        raise PipelineError(f"Internal check failed: {len(raw)} rows read but {len(placed)} accounted for")

    bad_cells = parsed.problems.loc[split.rejected.index] != ""
    if settings.id_column is not None:
        bad_cells.loc[~bad_cells.any(axis=1), settings.id_column] = True  # only the shared ID is wrong

    changes = build_change_log(
        raw, trimmed, parsed.text, split.clean, split.removed, source.header_changes, settings
    )
    return Result(
        clean=parsed.typed.loc[split.clean],
        clean_text=parsed.text.loc[split.clean],
        rejected=raw.loc[split.rejected.index].assign(**{REASON: split.rejected}),
        bad_cells=bad_cells,
        review=parsed.text.loc[split.review.index].assign(**{REASON: split.review}),
        unusual_cells=parsed.unusual.loc[split.review.index] != "",
        changes=changes,
        report=collect(raw, parsed, split, changes, source.skipped, source.not_read, settings),
        conflicts=split.conflicts,
        rows_per_source=source.rows_per_source,
        skipped=source.skipped,
        not_read=source.not_read,
    )


@dataclass
class Written:
    """What was saved and where to look for each list."""
    places: dict[str, str]
    not_in_workbook: str  # why the workbook holds only the summary, or ""
    old_files: list[str]  # separate files from an earlier run that this run did not replace


def write_results(result: Result, settings: Settings, base: Path) -> Written:
    """Write the workbook, and the separate files when they are wanted or needed."""
    reason = why_data_does_not_fit(result)
    files = {
        "clean": settings.clean_file, "rejected": settings.rejected_file,
        "changes": settings.changes_file, "review": settings.review_file,
    }
    folder = {"input": settings.input_folder}
    sheets = {"clean": CLEAN, "rejected": REJECTED, "changes": CHANGES, "review": REVIEW}

    places = folder | (files if reason else sheets)
    writers = {base / settings.workbook_file: partial(write_workbook, result, settings, places, not reason)}
    separate = settings.separate_files or bool(reason)
    if separate:
        numbers = [c.name for c in settings.columns if c.type in (WHOLE, DECIMAL)]
        excel = result.clean_text.assign(**{name: result.clean[name] for name in numbers})
        tables = {
            "clean": excel if settings.clean_file.endswith(".xlsx") else result.clean_text,
            "rejected": result.rejected, "changes": result.changes, "review": result.review,
        }
        for key, table in tables.items():
            writers[base / files[key]] = partial(write_table, table, file_type=Path(files[key]).suffix)
    write_all(writers)
    old = [] if separate else [name for name in files.values() if (base / name).exists()]
    return Written(folder | (files if separate else sheets), reason, old)


def show(result: Result, written: Written, settings: Settings) -> None:
    for name, count in result.rows_per_source.items():
        log.info("Read %s: %d rows", name, count)
    for label, count, place in result.report.totals:
        log.info("%-26s %d  (%s)", f"{label}:", count, written.places[place])
    log.info("Workbook: %s", settings.workbook_file)
    if written.not_in_workbook:
        log.warning("CHECK: the workbook has only the summary, because %s. The data is in the separate files "
                    "named above.", written.not_in_workbook)
    for name in written.old_files:
        log.warning("OLD FILE: %s is from an earlier run and was not updated", name)
    if result.conflicts:
        log.warning("CHECK: %s", conflict_warning(result.conflicts, settings.id_column))
    for name in result.not_read:
        log.warning("NOT READ: %s", name)
    for problem in result.skipped:
        log.warning("SKIPPED %s", problem)


def run(settings: Settings, base: Path = Path(".")) -> int:
    """Run the pipeline and return the exit code.

    0  finished
    1  stopped, output files not touched
    2  finished, but at least one file was left out (only with skip_bad_files)
    """
    try:
        for name in (settings.workbook_file, settings.log_file, settings.clean_file, settings.rejected_file,
                     settings.changes_file, settings.review_file):
            (base / name).parent.mkdir(parents=True, exist_ok=True)
        with run_logging(base / settings.log_file):
            return _run(settings, base)
    except OSError as error:
        print(f"STOPPED: {error.filename or settings.log_file} cannot be written ({error.strerror or error})", file=sys.stderr)
        return STOPPED


def _run(settings: Settings, base: Path) -> int:
    log.debug("Run started in %s (Python %s, pandas %s)", base.resolve(), platform.python_version(), pd.__version__)
    try:
        result = clean_folder(settings, base)
        written = write_results(result, settings, base)
    except PipelineError as error:
        log.error("STOPPED: %s", error)
    except Exception as error:
        log.error("STOPPED: unexpected %s: %s (details in %s)", type(error).__name__, error, settings.log_file)
        log.debug("Details", exc_info=True)
    else:
        show(result, written, settings)
        code = FINISHED_WITH_SKIPPED_FILES if result.skipped else FINISHED
        log.debug("Run finished with exit code %d", code)
        return code
    log.error("No output was written. Any output files already here are from an earlier run.")
    return STOPPED
