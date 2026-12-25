"""Transform: read every value by the rules of its column, noting what fails and what is unusual."""
import re
from dataclasses import dataclass

import pandas as pd

from .settings import DATE, DECIMAL, TEXT, WHOLE, Column, Settings, header_key
from .values import DEFAULT_STYLE, NUMBER_STYLES, date_text, number_reader, read_date

# Plain numbers only: an optional sign, digits and one decimal point. Anything else ("1E+05",
# "inf", words) is reported, not guessed. Currency signs and separators need a setting.
PLAIN_NUMBER = r"[+-]?(?:[0-9]+\.?[0-9]*|\.[0-9]+)"
EXCEL_ERRORS = ["#N/A", "#DIV/0!", "#REF!", "#VALUE!", "#NAME?", "#NUM!", "#NULL!", "#SPILL!", "#CALC!"]
# Beyond 15 digits a decimal number can no longer be stored exactly.
MAX_DIGITS = 15


@dataclass
class Parsed:
    """Four tables of the same shape."""
    typed: pd.DataFrame     # numbers and dates as real values; empty where there is a problem
    text: pd.DataFrame      # what is written to the clean file; the original where there is a problem
    problems: pd.DataFrame  # why a value cannot be used, or ""
    unusual: pd.DataFrame   # why a readable value deserves a look, or ""


def trim(raw: pd.DataFrame, settings: Settings) -> pd.DataFrame:
    trimmed = raw.copy()
    for name in settings.column_names:
        trimmed[name] = trimmed[name].str.strip()
    return trimmed


def quoted(text: pd.Series) -> pd.Series:
    return ": '" + text + "'"


def parse_text(text: pd.Series, column: Column) -> pd.Series:
    """Replace listed spellings, then apply the letter case."""
    if column.same_as:
        meanings = {header_key(v): name for name, variants in column.same_as for v in (name, *variants)}
        unique = pd.Series(text.unique(), dtype=object)
        text = text.map({value: meanings.get(header_key(value), value) for value in unique}).astype(text.dtype)
    if column.letter_case:
        text = text.str.upper() if column.letter_case == "upper" else text.str.lower()
    return text


def parse_numbers(text: pd.Series, column: Column, usable: pd.Series, native: pd.Series | None,
                  problem: pd.Series) -> tuple[pd.Series, pd.Series]:
    """Return the numbers and their plain text."""
    point = NUMBER_STYLES[column.written_as][2]
    plain = usable & text.str.fullmatch(PLAIN_NUMBER)
    if point != ".":
        # In a column written like 1.234,56 the text 1.234 means 1234. A real number cell in
        # Excel or JSON has no written style, so it is taken as it is.
        plain &= ~text.str.contains(".", regex=False) | (native if native is not None else False)

    result = text.copy()
    if column.currency or column.written_as != DEFAULT_STYLE:
        read = number_reader(column.written_as, column.currency)
        others = text[usable & ~plain]
        found = others.map({value: read(value) for value in others.unique()})
        found = found[found.notna()].astype(text.dtype)
        result[found.index] = found
        plain[found.index] = True

    wrong = usable & ~plain
    money = f" or a {' / '.join(column.currency)} amount" if column.currency else ""
    style = f" written like {column.written_as}" if column.written_as != DEFAULT_STYLE else ""
    problem[wrong] = f"is not a plain number{money}{style}" + quoted(text[wrong])
    too_long = plain & (result.str.count("[0-9]") > MAX_DIGITS)
    problem[too_long] = "has too many digits to store exactly" + quoted(text[too_long])

    numbers = pd.to_numeric(result.where(plain & ~too_long)).astype("float64")
    if column.type == DECIMAL:
        return numbers, result
    fraction = numbers.notna() & (numbers % 1 != 0)
    problem[fraction] = "is not a whole number" + quoted(text[fraction])
    whole = numbers.mask(fraction).astype("Int64")
    return whole, whole.astype("string").fillna(result.astype("string")).astype(text.dtype)


def parse_dates(text: pd.Series, column: Column, usable: pd.Series, problem: pd.Series) -> tuple[pd.Series, pd.Series]:
    """Return the dates and their text, such as 2024-03-05."""
    read = {value: read_date(value, column.order) for value in text[usable].unique()}
    failed = {value: reason for value, reason in read.items() if isinstance(reason, str)}
    wrong = usable & text.isin(list(failed))
    problem[wrong] = text[wrong].map(failed).astype(object) + quoted(text[wrong])
    good = usable & ~wrong
    dates = pd.Series(None, index=text.index, dtype=object)
    dates[good] = pd.Series([read[value] for value in text[good]], index=text.index[good], dtype=object)
    written = {value: date_text(date) for value, date in read.items() if value not in failed}
    result = text.copy()
    result[good] = text[good].map(written).astype(text.dtype)
    return dates, result


def find_unusual(typed: pd.Series, text: pd.Series, column: Column, good: pd.Series) -> pd.Series:
    """Describe values that can be read but break a rule of the column."""
    note = pd.Series("", index=text.index, dtype=object)

    def add(rows: pd.Series, reason) -> None:
        note[rows] = note[rows].where(note[rows] == "", note[rows] + " and ") + reason

    values = typed[good]
    for limit, word, breaks in ((column.min, "below the lowest", lambda v, m: v < m),
                                (column.max, "above the highest", lambda v, m: v > m)):
        if limit is not None and len(values):
            shown = date_text(limit) if column.type == DATE else f"{limit:.15g}"
            rows = values.index[breaks(values, limit).astype(bool)]
            add(rows, "is " + text[rows] + f", {word} value {shown}")
    if column.allowed:
        rows = text.index[good & ~text.isin(list(column.allowed))]
        add(rows, "is not one of the allowed values" + quoted(text[rows]))
    if column.pattern:
        known = text[good]
        fits = {value: bool(re.fullmatch(column.pattern, value)) for value in known.unique()}
        rows = known.index[~known.map(fits).astype(bool)]
        add(rows, "does not fit the pattern" + quoted(text[rows]))
    return note


def parse_column(text: pd.Series, column: Column, native: pd.Series | None = None):
    """Return typed values, text, problems and unusual values for one column.

    A value with a problem is left empty. It is never replaced by 0.
    """
    problem = pd.Series("", index=text.index, dtype=object)
    blank = text == ""
    if column.required:
        problem[blank] = "is blank"
    excel_error = text.isin(EXCEL_ERRORS)
    problem[excel_error] = "is an Excel error" + quoted(text[excel_error])
    usable = ~blank & ~excel_error

    if column.type == TEXT:
        typed = result = parse_text(text, column).where(usable, text)
    elif column.type == DATE:
        typed, result = parse_dates(text, column, usable, problem)
    else:
        typed, result = parse_numbers(text, column, usable, native, problem)

    unusual = find_unusual(typed, result, column, usable & (problem == ""))
    if column.reject_unusual:
        problem = problem.where(unusual == "", unusual)
        unusual = pd.Series("", index=text.index, dtype=object)
    return typed, result, problem, unusual


def parse(trimmed: pd.DataFrame, settings: Settings, native: pd.DataFrame | None = None) -> Parsed:
    typed, text = trimmed.copy(), trimmed.copy()
    problems, unusual = pd.DataFrame(index=trimmed.index), pd.DataFrame(index=trimmed.index)
    for column in settings.columns:
        name = column.name
        flags = native[name] if native is not None and name in native else None
        typed[name], text[name], problems[name], unusual[name] = parse_column(trimmed[name], column, flags)
    return Parsed(typed, text, problems, unusual)
