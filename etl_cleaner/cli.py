"""The commands: run a job, or check its settings and files without writing anything."""
import argparse
import sys
from pathlib import Path

from .config import load_settings
from .errors import PipelineError
from .extract import extract
from .pipeline import FINISHED, STOPPED, run
from .settings import DATE, Column, Settings
from .values import DAY_FIRST, DEFAULT_STYLE, date_text

DEFAULT_FILE = "pipeline.yaml"


class Parser(argparse.ArgumentParser):
    def error(self, message: str):
        """Exit code 2 means "finished with files left out", so a wrong command must not use it."""
        self.print_usage(sys.stderr)
        self.exit(STOPPED, f"STOPPED: {message}\n")


def describe_rules(column: Column) -> list[str]:
    rules = []
    if column.currency:
        rules.append(f"removes the sign {' or '.join(column.currency)}; any other currency is rejected")
    if column.written_as != DEFAULT_STYLE:
        rules.append(f"reads numbers written like {column.written_as}")
    if column.type == DATE:
        rules.append(f"reads 03/04/2024 as {'3 April' if column.order == DAY_FIRST else 'March 4'} 2024"
                     if column.order else "rejects dates like 03/04/2024, because no order is set")
    for name, variants in column.same_as:
        rules.append(f"writes {', '.join(variants)} as {name}")
    if column.letter_case:
        rules.append(f"writes everything in {column.letter_case} case")
    usual = []
    for word, limit in (("at least", column.min), ("at most", column.max)):
        if limit is not None:
            usual.append(f"{word} {date_text(limit) if column.type == DATE else format(limit, '.15g')}")
    if column.allowed:
        usual.append(f"one of {', '.join(column.allowed)}")
    if column.pattern:
        usual.append(f"like {column.pattern}")
    if usual:
        rules.append(f"expects {' and '.join(usual)}; other values go to "
                     f"{'Rejected' if column.reject_unusual else 'Review'}")
    return rules


def describe(settings: Settings) -> list[str]:
    """Say in words what the settings will do."""
    lines = [f"Reads:   every supported file in {settings.input_folder}",
             f"Writes:  {settings.workbook_file}" + (" and separate files" if settings.separate_files else "")]
    if settings.id_column:
        lines.append(f"Row ID:  {settings.id_column}. Identical rows are removed. Rows with the same ID but different "
                     f"values go to {'Rejected' if settings.reject_id_conflicts else 'Review'}.")
    else:
        inside = "removed" if settings.remove_repeats_within_file else "kept and listed in Review"
        lines.append(f"Row ID:  none. Rows repeated in another file are removed; repeats inside one file are {inside}.")
    lines.append("Columns:")
    for column in settings.columns:
        extra = ", required" if column.required else ""
        other = f", also called {', '.join(column.also_called)}" if column.also_called else ""
        lines.append(f"  {column.name}: {column.type}{extra}{other}")
        lines += [f"      {rule}" for rule in describe_rules(column)]
    return lines


def check(settings: Settings, base: Path) -> int:
    print("\n".join(describe(settings)))
    source = extract(base / settings.input_folder, settings)
    print("Files:")
    for name, count in source.rows_per_source.items():
        print(f"  {name}: {count} rows, columns match")
    for name in source.not_read:
        print(f"  NOT READ: {name}")
    for problem in source.skipped:
        print(f"  WILL BE SKIPPED: {problem}")
    print("Ready to run. Nothing was written.")
    return FINISHED


def main(arguments: list[str] | None = None) -> int:
    parser = Parser(
        prog="etl_data_cleaner.py",
        description="Merge and clean spreadsheets, using a settings file.",
        epilog="Exit codes: 0 finished, 1 stopped with nothing written, 2 finished but a file was left out.")
    parser.add_argument("command", nargs="?", default="run", metavar="run|check",
                        help="run the job (the default), or check the settings and files without writing anything")
    parser.add_argument("settings", nargs="?", default=None, metavar="FILE",
                        help=f"the settings file (default: {DEFAULT_FILE} in the current folder)")
    options = parser.parse_args(arguments)
    command, file = options.command, options.settings
    if command not in ("run", "check"):
        if file is None and command.lower().endswith((".yaml", ".yml")):
            command, file = "run", command  # "etl_data_cleaner.py shop.yaml"
        else:
            parser.error(f"unknown command '{command}'; use run or check")

    path = Path(file or DEFAULT_FILE)
    try:
        settings = load_settings(path)
        if command == "check":
            return check(settings, path.parent)
    except PipelineError as error:
        print(f"STOPPED: {error}\nNothing was written.", file=sys.stderr)
        return STOPPED
    return run(settings, path.parent)
