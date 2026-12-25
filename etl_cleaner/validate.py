"""Validate: handle repeated rows, and split the rest into clean and rejected."""
from dataclasses import dataclass

import pandas as pd

from .settings import SOURCE_FILE, SOURCE_ROW, Settings
from .transform import Parsed


@dataclass
class Split:
    """Row labels and notes. Every input row is in exactly one of clean, rejected, removed."""
    clean: pd.Index
    rejected: pd.Series  # why each rejected row was rejected
    removed: pd.Series   # which row each removed duplicate matches
    review: pd.Series    # rows that are in the clean file but deserve a look, and why
    conflicts: int       # rejected rows that share an ID with a different valid row
    valid_copies: int    # rejected rows whose valid copy is in the clean file


def comparable(parsed: Parsed, settings: Settings) -> pd.DataFrame:
    """One text form per value, so that 113 and 113.0 in a number column count as equal.

    Dates and listed spellings already have one form. Unreadable values keep their original text.
    """
    result = pd.DataFrame(index=parsed.text.index)
    for name in settings.column_names:
        result[name] = parsed.text[name].astype("string")
        if pd.api.types.is_numeric_dtype(parsed.typed[name]):
            result[name] = parsed.typed[name].astype("Float64").astype("string").fillna(result[name])
    return result


def join_reasons(problems: pd.DataFrame) -> pd.Series:
    reasons = pd.Series("", index=problems.index, dtype=object)
    for name in problems.columns:
        has = problems[name] != ""
        text = name + " " + problems.loc[has, name]
        existing = reasons[has]
        reasons[has] = existing.where(existing == "", existing + "; ") + text
    return reasons


def find_repeats(values: pd.DataFrame, files: pd.Series, settings: Settings) -> tuple[pd.Series, pd.Series]:
    """Return two series: removed row -> the row it matches, and kept repeat -> the first such row.

    Without an ID column, the number of copies kept is the most found in any one file. A line
    that is twice in January and twice in an overlapping export is kept twice, not four times.
    """
    content = values.groupby(settings.column_names, sort=False, dropna=False).ngroup()
    labels = pd.Series(values.index, index=values.index)
    first_with_content = labels.groupby(content).transform("first")

    if settings.id_column is not None or settings.remove_repeats_within_file:
        matches = first_with_content
    else:
        copy_number = content.groupby([content, files], sort=False).cumcount()
        matches = labels.groupby([content, copy_number]).transform("first")

    removed = matches[matches != labels]
    kept = first_with_content.drop(removed.index)
    return removed, kept[kept != labels[kept.index]]


def id_conflicts(valid: pd.Index, values: pd.DataFrame, where: pd.Series, settings: Settings) -> pd.Series:
    """Describe valid rows that share an ID. Identical rows are already gone, so these differ."""
    if settings.id_column is None:
        return pd.Series(dtype=object)
    ids = values.loc[valid, settings.id_column]
    ids = ids[ids.duplicated(keep=False)]
    rows_by_id: dict[str, list] = {}
    for label, value in ids.items():
        rows_by_id.setdefault(value, []).append(label)
    notes = {}
    for label, value in ids.items():
        others = [where[other] for other in rows_by_id[value] if other != label]
        more = f" and {len(others) - 1} more" if len(others) > 1 else ""
        notes[label] = f"same {settings.id_column} as {others[0]}{more} but different values"
    return pd.Series(notes, dtype=object)


def valid_copy_notes(
    rejected: pd.Index, clean: pd.Index, values: pd.DataFrame, problems: pd.DataFrame,
    where: pd.Series, settings: Settings,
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
                notes[label] = f" (valid copy kept: {where[clean_label]})"
                break
    return notes


def split_rows(raw: pd.DataFrame, parsed: Parsed, settings: Settings) -> Split:
    """Remove repeats, then reject unusable rows, then look at shared IDs.

    The order matters: shared IDs are compared only among valid rows, so a bad copy can
    never push out a good one.
    """
    where = raw[SOURCE_FILE] + " row " + raw[SOURCE_ROW].astype(str)
    values, problems = comparable(parsed, settings), parsed.problems
    removed, kept_repeats = find_repeats(values, raw[SOURCE_FILE], settings)

    remaining = raw.index.drop(removed.index)
    bad = (problems.loc[remaining] != "").any(axis=1)
    unusable, valid = remaining[bad], remaining[~bad]

    conflicts = id_conflicts(valid, values, where, settings)
    review = "identical to " + where[kept_repeats].set_axis(kept_repeats.index)
    clean = valid
    if settings.reject_id_conflicts:
        clean = valid.drop(conflicts.index)
    else:
        review = pd.concat([review, conflicts])
    unusual = parsed.unusual.loc[clean]
    unusual = join_reasons(unusual[(unusual != "").any(axis=1)])
    review = pd.concat([review[review.index.isin(clean)], unusual])
    if not review.index.is_unique:  # a row can be both a repeat and unusual
        review = review.groupby(level=0).agg("; ".join)
    review = review.sort_index()

    reasons = join_reasons(problems.loc[unusable])
    copies = valid_copy_notes(unusable, clean, values, problems, where, settings)
    reasons += copies
    if settings.reject_id_conflicts:
        reasons = pd.concat([reasons, conflicts]).sort_index()
    return Split(
        clean, reasons, "same as " + where[removed].set_axis(removed.index), review,
        conflicts=len(conflicts) if settings.reject_id_conflicts else 0,
        valid_copies=int((copies != "").sum()),
    )
