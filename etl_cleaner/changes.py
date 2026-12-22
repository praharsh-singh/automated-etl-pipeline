"""Change log: one line for every changed cell and every removed row."""
import pandas as pd

from .extract import SOURCE_FILE, SOURCE_ROW
from .settings import Settings

COLUMNS = [SOURCE_FILE, SOURCE_ROW, "column", "old_value", "new_value", "rule", "detail"]


def build_change_log(
    raw: pd.DataFrame, trimmed: pd.DataFrame, output: pd.DataFrame, clean: pd.Index,
    removed: pd.Series, header_changes: list[tuple[str, str, str]], settings: Settings,
) -> pd.DataFrame:
    """Compare the input text with the text written to the clean file.

    It is built from that comparison, not from notes taken by each step, so a step cannot
    change a value without it showing up here. Rejected rows are not listed: they keep their
    original text in the rejected file.
    """
    parts = [pd.DataFrame(
        [(file, 1, new, old, new, "header cleaned", "") for file, old, new in header_changes],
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
            "rule": rule, "detail": "",
        }))
    parts.append(pd.DataFrame({
        SOURCE_FILE: raw.loc[removed.index, SOURCE_FILE], SOURCE_ROW: raw.loc[removed.index, SOURCE_ROW],
        "column": "", "old_value": "", "new_value": "", "rule": "duplicate row removed", "detail": removed,
    }))
    log = pd.concat([part for part in parts if len(part)] or parts[:1], ignore_index=True)
    return log.sort_values([SOURCE_FILE, SOURCE_ROW], kind="stable", ignore_index=True)
