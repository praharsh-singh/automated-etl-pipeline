"""Change log: one line for every changed cell and every removed row."""
import pandas as pd

from .settings import SOURCE_FILE, SOURCE_ROW, Settings, header_key

COLUMNS = [SOURCE_FILE, SOURCE_ROW, "column", "old_value", "new_value", "rule", "detail"]
HEADER_CLEANED, HEADER_RENAMED = "header cleaned", "header renamed"


def describe_trim(old: str, trimmed: str) -> str:
    """Say in words what was trimmed, since a space at the end of a cell cannot be seen."""
    if old == trimmed or old.strip() != trimmed:
        return ""
    start = len(old) - len(old.lstrip()) if trimmed else len(old)
    parts = [(old[:start], "start"), (old[start + len(trimmed):], "end")]
    kind = "space" if not old.replace(trimmed, "", 1).strip(" ") else "blank character"
    said = [f"{len(cut)} {kind}{'s' if len(cut) > 1 else ''} at {side}" for cut, side in parts if cut]
    return "removed " + ", ".join(said) if trimmed else f"removed {len(old)} {kind}{'s' if len(old) > 1 else ''}"


def describe_header(old: str, new: str) -> tuple[str, str]:
    if header_key(old) != header_key(new):
        return HEADER_RENAMED, f"the settings list '{old.strip()}' as another name for '{new}'"
    return HEADER_CLEANED, describe_trim(old, new) or "matched ignoring spaces and letter case"


def build_change_log(
    raw: pd.DataFrame, trimmed: pd.DataFrame, output: pd.DataFrame, clean: pd.Index,
    removed: pd.Series, header_changes: list[tuple[str, int, str, str]], settings: Settings,
) -> pd.DataFrame:
    """Compare the input text with the text written to the clean file.

    It is built from that comparison, not from notes taken by each step, so a step cannot
    change a value without it showing up here. Rejected rows are not listed: they keep their
    original text in the rejected file.
    """
    parts = [pd.DataFrame(
        [(file, row, new, old, new, *describe_header(old, new)) for file, row, old, new in header_changes],
        columns=COLUMNS,
    )]
    for name in settings.column_names:
        old, new, stripped = raw.loc[clean, name], output.loc[clean, name], trimmed.loc[clean, name]
        changed = clean[old != new]
        spaces, number = stripped[changed] != old[changed], new[changed] != stripped[changed]
        rule = pd.Series("spaces trimmed", index=changed, dtype=object)
        rule[number] = "number format"
        rule[spaces & number] = "spaces trimmed, number format"
        parts.append(pd.DataFrame({
            SOURCE_FILE: raw.loc[changed, SOURCE_FILE], SOURCE_ROW: raw.loc[changed, SOURCE_ROW],
            "column": name, "old_value": old[changed], "new_value": new[changed],
            "rule": rule,
            "detail": [describe_trim(o, s) for o, s in zip(old[changed], stripped[changed])],
        }))
    parts.append(pd.DataFrame({
        SOURCE_FILE: raw.loc[removed.index, SOURCE_FILE], SOURCE_ROW: raw.loc[removed.index, SOURCE_ROW],
        "column": "", "old_value": "", "new_value": "", "rule": "duplicate row removed", "detail": removed,
    }))
    log = pd.concat([part for part in parts if len(part)] or parts[:1], ignore_index=True)
    return log.sort_values([SOURCE_FILE, SOURCE_ROW], kind="stable", ignore_index=True)
