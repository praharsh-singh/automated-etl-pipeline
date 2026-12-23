"""Transform: trim text and turn number columns into numbers, noting every failure."""
import pandas as pd

from .settings import DECIMAL, TEXT, WHOLE, Settings

# Plain numbers only: an optional sign, digits and one decimal point. Anything else
# (currency signs, thousands commas, "1E+05", "inf", words) is reported, not guessed.
PLAIN_NUMBER = r"[+-]?(?:[0-9]+\.?[0-9]*|\.[0-9]+)"
EXCEL_ERRORS = ["#N/A", "#DIV/0!", "#REF!", "#VALUE!", "#NAME?", "#NUM!", "#NULL!", "#SPILL!", "#CALC!"]
# Beyond 15 digits a decimal number can no longer be stored exactly.
MAX_DIGITS = 15


def trim(raw: pd.DataFrame, settings: Settings) -> pd.DataFrame:
    trimmed = raw.copy()
    for name in settings.column_names:
        trimmed[name] = trimmed[name].str.strip()
    return trimmed


def parse_column(text: pd.Series, kind: str, required: bool) -> tuple[pd.Series, pd.Series]:
    """Return the typed values and a problem description per row ("" means no problem).

    A value with a problem is left empty. It is never replaced by 0.
    """
    problem = pd.Series("", index=text.index, dtype=object)
    blank = text == ""
    if required:
        problem[blank] = "is blank"
    excel_error = text.isin(EXCEL_ERRORS)
    problem[excel_error] = "is an Excel error: '" + text[excel_error] + "'"
    if kind == TEXT:
        return text, problem

    plain = text.str.fullmatch(PLAIN_NUMBER)
    not_number = ~blank & ~plain & ~excel_error
    problem[not_number] = "is not a plain number: '" + text[not_number] + "'"

    too_long = plain & (text.str.count("[0-9]") > MAX_DIGITS)
    problem[too_long] = "has too many digits to store exactly: '" + text[too_long] + "'"

    numbers = pd.to_numeric(text.where(plain & ~too_long)).astype("float64")
    if kind == WHOLE:
        fraction = numbers.notna() & (numbers % 1 != 0)
        problem[fraction] = "is not a whole number: '" + text[fraction] + "'"
        return numbers.mask(fraction).astype("Int64"), problem
    assert kind == DECIMAL
    return numbers, problem


def parse(trimmed: pd.DataFrame, settings: Settings) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Return the typed table and a table of problems with one column per data column."""
    typed = trimmed.copy()
    problems = pd.DataFrame(index=trimmed.index)
    for column in settings.columns:
        typed[column.name], problems[column.name] = parse_column(
            trimmed[column.name], column.type, column.required
        )
    return typed, problems


def output_text(trimmed: pd.DataFrame, typed: pd.DataFrame, settings: Settings) -> pd.DataFrame:
    """Return the text that goes into the clean file.

    Decimal numbers keep the text of the source file, so saving cannot alter them. Whole
    numbers are written without a decimal part: "2.0" becomes "2".
    """
    text = trimmed.copy()
    for column in settings.columns:
        if column.type == WHOLE:
            text[column.name] = typed[column.name].astype("string").fillna("").astype(str)
    return text
