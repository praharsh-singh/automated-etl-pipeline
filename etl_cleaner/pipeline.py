"""Run the steps in order and check that no row was lost."""
import platform
import sys
from dataclasses import dataclass
from functools import partial
from pathlib import Path

import pandas as pd

from .changes import build_change_log
from .errors import PipelineError
from .extract import extract
from .load import write_all, write_table
from .report import ReportData, collect, conflict_warning, write_report
from .runlog import log, run_logging
from .settings import Settings
from .transform import output_text, parse, trim
from .validate import REASON, split_rows

FINISHED, STOPPED, FINISHED_WITH_SKIPPED_FILES = 0, 1, 2


@dataclass
class Result:
    clean: pd.DataFrame       # with real number types, for Excel and calculations
    clean_text: pd.DataFrame  # the same rows as text, for CSV
    rejected: pd.DataFrame
    review: pd.DataFrame
    changes: pd.DataFrame
    report: ReportData
    conflicts: int            # rejected rows that share an ID with a different valid row
    rows_per_source: dict[str, int]
    skipped: list[str]
    not_read: list[str]

    @property
    def duplicates_removed(self) -> int:
        return int((self.changes["rule"] == "duplicate row removed").sum())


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
        report=collect(raw, text, problems, split, changes, source.skipped, source.not_read, settings),
        conflicts=split.conflicts,
        rows_per_source=source.rows_per_source,
        skipped=source.skipped,
        not_read=source.not_read,
    )


def write_results(result: Result, settings: Settings, base: Path) -> None:
    """Write the four data files and the report together."""
    clean = result.clean if settings.clean_file.endswith(".xlsx") else result.clean_text
    tables = {
        settings.clean_file: clean, settings.rejected_file: result.rejected,
        settings.changes_file: result.changes, settings.review_file: result.review,
    }
    writers = {
        base / name: partial(write_table, table, file_type=Path(name).suffix) for name, table in tables.items()
    }
    writers[base / settings.report_file] = partial(write_report, result.report)
    write_all(writers)


def show(result: Result, settings: Settings) -> None:
    for name, count in result.rows_per_source.items():
        log.info("Read %s: %d rows", name, count)
    for label, count, place in result.report.totals:
        log.info("%-26s %d  (%s)", f"{label}:", count, place)
    log.info("Report: %s", settings.report_file)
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
        with run_logging(base / settings.log_file):
            return _run(settings, base)
    except OSError as error:
        print(f"STOPPED: {settings.log_file} cannot be written ({error.strerror or error})", file=sys.stderr)
        return STOPPED


def _run(settings: Settings, base: Path) -> int:
    log.debug("Run started in %s (Python %s, pandas %s)", base.resolve(), platform.python_version(), pd.__version__)
    try:
        result = clean_folder(settings, base)
        write_results(result, settings, base)
    except PipelineError as error:
        log.error("STOPPED: %s", error)
    except Exception as error:
        log.error("STOPPED: unexpected %s: %s (details in %s)", type(error).__name__, error, settings.log_file)
        log.debug("Details", exc_info=True)
    else:
        show(result, settings)
        code = FINISHED_WITH_SKIPPED_FILES if result.skipped else FINISHED
        log.debug("Run finished with exit code %d", code)
        return code
    log.error("No output was written. Any output files already here are from an earlier run.")
    return STOPPED
