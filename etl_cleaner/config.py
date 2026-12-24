"""Read the settings file and explain anything that is wrong with it, by line."""
import difflib
from pathlib import Path

import yaml

from .errors import PipelineError
from .settings import DECIMAL, TEXT, WHOLE, Column, Settings

YES, NO = ("yes", "true", "on"), ("no", "false", "off")
TYPES = (TEXT, WHOLE, DECIMAL)

TOP_LEVEL = ("input_folder", "workbook", "log", "columns", "row_id", "row_id_conflicts",
             "repeats_in_one_file", "skip_bad_files", "separate_files", "file_names")
COLUMN_OPTIONS = ("type", "required", "also_called")
FILE_NAMES = {"clean": "clean_data.csv", "rejected": "rejected.csv", "changes": "changes.csv", "review": "review.csv"}


class Reader:
    """Walks the file and collects every problem, so one check reports them all.

    It works on the parsed lines instead of finished values. That keeps line numbers for the
    messages, and keeps YAML from turning a column called No into False or 2024 into a number.
    """

    def __init__(self, file_name: str):
        self.file_name = file_name
        self.problems: list[tuple[int, str]] = []

    def problem(self, node, text: str) -> None:
        self.problems.append((node.start_mark.line + 1, text))

    def text(self, node, what: str) -> str:
        if not isinstance(node, yaml.ScalarNode):
            self.problem(node, f"{what} must be a single value")
            return ""
        value = node.value.strip()
        if value[:1] in "“”‘’" and value:
            self.problem(node, f'{what} has curly quotes; use straight quotes (") or none')
        return value

    def yes_no(self, node, what: str) -> bool:
        value = self.text(node, what).lower()
        if value not in YES + NO:
            self.problem(node, f"{what} must be yes or no, not '{value}'")
        return value in YES

    def choice(self, node, what: str, options: tuple[str, ...]) -> str:
        value = " ".join(self.text(node, what).lower().split())
        if value not in options:
            self.problem(node, f"{what} must be {' or '.join(options)}, not '{value}'{closest(value, options)}")
            return options[0]
        return value

    def section(self, node, what: str, allowed=None) -> dict:
        """Return name -> (name node, value node), reporting repeated and unknown names."""
        if not isinstance(node, yaml.MappingNode):
            self.problem(node, f"{what} must be a list of 'name: value' lines")
            return {}
        found = {}
        for name_node, value_node in node.value:
            name = self.text(name_node, f"a name in {what}")
            if name in found:
                self.problem(name_node, f"'{name}' appears twice in {what}")
            elif allowed is not None and name not in allowed:
                self.problem(name_node, f"unknown setting '{name}' in {what}{closest(name, allowed)}")
            else:
                found[name] = (name_node, value_node)
        return found


def closest(value: str, options) -> str:
    match = difflib.get_close_matches(value, options, n=1)
    return f". Did you mean '{match[0]}'?" if match else f". Possible: {', '.join(options)}"


def read_column(reader: Reader, name: str, node) -> Column:
    what = f"column '{name}'"
    if isinstance(node, yaml.ScalarNode):  # the short form, "Customer: text", or nothing at all
        return Column(name, reader.choice(node, f"the type of {what}", TYPES) if node.value.strip() else TEXT)
    options = reader.section(node, what, COLUMN_OPTIONS)
    kind, required, other_names = TEXT, False, []
    if "type" in options:
        kind = reader.choice(options["type"][1], f"the type of {what}", TYPES)
    if "required" in options:
        required = reader.yes_no(options["required"][1], f"'required' of {what}")
    if "also_called" in options:
        value = options["also_called"][1]
        items = value.value if isinstance(value, yaml.SequenceNode) else [value]
        other_names = [reader.text(item, f"'also_called' of {what}") for item in items]
    return Column(name, kind, required, tuple(n for n in other_names if n))


def read_settings(root, reader: Reader) -> dict:
    top = reader.section(root, "the settings", TOP_LEVEL)
    for name in ("input_folder", "columns"):
        if name not in top:
            reader.problem(root, f"'{name}' is missing")
    values = {}

    def take(name: str, read, *extra):
        if name in top:
            return read(top[name][1], f"'{name}'", *extra)
        return None

    values["input_folder"] = take("input_folder", reader.text) or ""
    if "input_folder" in top and not values["input_folder"]:
        reader.problem(top["input_folder"][1], "'input_folder' is empty")
    values["workbook_file"] = take("workbook", reader.text) or "cleaned_data.xlsx"
    # Files that are not named go next to the workbook.
    folder = Path(values["workbook_file"]).parent
    values["log_file"] = take("log", reader.text) or (folder / "etl_run.log").as_posix()
    names = dict(FILE_NAMES)
    if "file_names" in top:
        for key, (_, node) in reader.section(top["file_names"][1], "file_names", tuple(FILE_NAMES)).items():
            names[key] = reader.text(node, f"file name '{key}'")
    for key, name in names.items():
        values[f"{key}_file"] = name if Path(name).parent != Path(".") else (folder / name).as_posix()

    values["id_column"] = take("row_id", reader.text) or None
    values["reject_id_conflicts"] = take("row_id_conflicts", reader.choice, ("reject", "review")) != "review"
    values["remove_repeats_within_file"] = take(
        "repeats_in_one_file", reader.choice, ("review", "remove")) == "remove"
    values["skip_bad_files"] = bool(take("skip_bad_files", reader.yes_no))
    values["separate_files"] = bool(take("separate_files", reader.yes_no))

    columns = reader.section(top["columns"][1], "columns") if "columns" in top else {}
    values["columns"] = tuple(read_column(reader, name, value) for name, (_, value) in columns.items())
    if "columns" in top and not columns:
        reader.problem(top["columns"][1], "'columns' has no columns")
    return values


def load_settings(path: Path) -> Settings:
    """Read a settings file, or raise PipelineError listing every problem with its line."""
    try:
        text = path.read_text(encoding="utf-8-sig")
    except FileNotFoundError as error:
        raise PipelineError(f"Settings file not found: {path}") from error
    except UnicodeError as error:
        raise PipelineError(f"{path.name}: is not a plain text file") from error
    except OSError as error:
        raise PipelineError(f"{path.name}: cannot be read ({error.strerror or error})") from error

    try:
        root = yaml.compose(text, Loader=yaml.BaseLoader)
    except yaml.YAMLError as error:
        mark = getattr(error, "problem_mark", None)
        line = f" line {mark.line + 1}" if mark else ""
        hint = "use spaces, not tabs, at the start of a line" if "\\t" in str(error) else (
            "check for a missing colon, bracket or quote, and that lines are indented evenly")
        raise PipelineError(f"{path.name}{line}: cannot be understood; {hint}") from error
    if root is None:
        raise PipelineError(f"{path.name}: is empty")

    reader = Reader(path.name)
    values = read_settings(root, reader)
    if reader.problems:
        lines = "\n".join(f"  - line {line}: {text}" for line, text in sorted(set(reader.problems)))
        raise PipelineError(f"{path.name} needs fixing first:\n{lines}")
    try:
        return Settings(**values)
    except ValueError as error:
        raise PipelineError(f"{path.name}: {error}") from error
