"""Validate: find exact duplicates, and split rows into clean and rejected."""
import pandas as pd

from .extract import SOURCE_FILE, SOURCE_ROW
from .settings import Settings

REASON = "reason"


def comparable(trimmed: pd.DataFrame, typed: pd.DataFrame, settings: Settings) -> pd.DataFrame:
    """One text form per value, so that 113 and 113.0 in a number column count as equal.

    Values that could not be read as numbers keep their original text.
    """
    result = pd.DataFrame(index=trimmed.index)
    for name in settings.column_names:
        if pd.api.types.is_numeric_dtype(typed[name]):
            as_number = typed[name].astype("Float64").astype("string")
            result[name] = as_number.fillna(trimmed[name].astype("string"))
        else:
            result[name] = trimmed[name].astype("string")
    return result


def join_reasons(problems: pd.DataFrame) -> pd.Series:
    reasons = pd.Series("", index=problems.index, dtype=object)
    for name in problems.columns:
        has = problems[name] != ""
        text = name + " " + problems.loc[has, name]
        existing = reasons[has]
        reasons[has] = existing.where(existing == "", existing + "; ") + text
    return reasons


def valid_copy_notes(
    rejected: pd.Index, clean: pd.Index, values: pd.DataFrame, problems: pd.DataFrame,
    origin: pd.DataFrame, settings: Settings,
) -> pd.Series:
    """For each rejected row, name a clean row with the same ID and no conflicting value.

    Rows that share an ID but disagree on a readable value get no note: they may be
    different records.
    """
    notes = pd.Series("", index=rejected, dtype=object)
    if settings.id_column is None or rejected.empty:
        return notes
    names = settings.column_names
    id_position = names.index(settings.id_column)
    wanted = set(values.loc[rejected, settings.id_column]) - {""}
    candidates = clean[values.loc[clean, settings.id_column].isin(wanted)]

    by_id: dict[str, list] = {}
    for label, row in zip(candidates, values.loc[candidates, names].itertuples(index=False, name=None)):
        by_id.setdefault(row[id_position], []).append((label, row))

    rejected_rows = values.loc[rejected, names].itertuples(index=False, name=None)
    rejected_problems = problems.loc[rejected, names].itertuples(index=False, name=None)
    for label, row, bad in zip(rejected, rejected_rows, rejected_problems):
        for clean_label, clean_row in by_id.get(row[id_position], []):
            if all(b != "" or mine == theirs for b, mine, theirs in zip(bad, row, clean_row)):
                file, number = origin.loc[clean_label, [SOURCE_FILE, SOURCE_ROW]]
                notes[label] = f"valid copy kept: {file} row {number}"
                break
    return notes


def split_rows(
    raw: pd.DataFrame, trimmed: pd.DataFrame, typed: pd.DataFrame,
    problems: pd.DataFrame, settings: Settings,
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Return (clean, rejected, duplicates). Every input row lands in exactly one of them.

    Only exact duplicates are removed here, keeping the first. Rows that share an ID but
    differ are left for the number checks, so a bad copy can never push out a good one.
    """
    values = comparable(trimmed, typed, settings)
    duplicate = values.duplicated(keep="first")
    bad = (problems != "").any(axis=1)

    clean = typed[~duplicate & ~bad]
    is_rejected = ~duplicate & bad
    # Rejected rows show the original text, exactly as it was in the file.
    rejected = raw[is_rejected].copy()
    reasons = join_reasons(problems[is_rejected])
    notes = valid_copy_notes(rejected.index, clean.index, values, problems, raw, settings)
    rejected[REASON] = reasons + notes.where(notes == "", " (" + notes + ")")
    return clean, rejected, raw[duplicate]
