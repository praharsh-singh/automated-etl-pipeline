"""The rules of a column: currency, number styles, dates, spellings and unusual values."""
import csv
import json
import random
from datetime import datetime, timedelta
from decimal import Decimal

import openpyxl
import pytest

from etl_cleaner.cli import main
from etl_cleaner.config import load_settings
from etl_cleaner.errors import PipelineError
from etl_cleaner.pipeline import clean_folder
from etl_cleaner.values import NUMBER_STYLES, number_reader, read_date


@pytest.fixture
def clean(tmp_path):
    """clean("Price: {...}", ["1", "2"]) runs one column plus a row number through the pipeline."""
    (tmp_path / "in").mkdir()

    def run(column, values, extra=""):
        name = column.split(":")[0]
        with open(tmp_path / "in" / "a.csv", "w", newline="", encoding="utf-8") as handle:
            csv.writer(handle).writerows([["No", name]] + [[i, v] for i, v in enumerate(values)])
        settings = tmp_path / "job.yaml"
        settings.write_text(f"input_folder: in\n{extra}columns:\n  No: text\n  {column}\n", encoding="utf-8")
        return clean_folder(load_settings(settings), tmp_path)

    return run


def outcome(result, name):
    """row number -> clean text, or the reason it was rejected"""
    found = dict(zip(result.clean_text["No"], result.clean_text[name]))
    found |= dict(zip(result.rejected["No"], result.rejected["reason"]))
    return [found[key] for key in sorted(found, key=int)]


def review(result):
    return dict(zip(result.review["No"], result.review["reason"]))


# --- currency and number styles ---------------------------------------------------

def test_the_listed_currency_is_removed_and_any_other_is_rejected(clean):
    values = ["$30.00", "30 $", "-$5", "$-5.50", "$ 7", "+$1", "12", "£30.00", "$30.00 USD", "$$3", "$3$", "$", "-$-3", "USD"]
    result = clean('Price: {type: decimal number, currency: "$"}', values)
    assert outcome(result, "Price")[:7] == ["30.00", "30", "-5", "-5.50", "7", "1", "12"]
    assert outcome(result, "Price")[7:] == [
        f"Price is not a plain number or a $ amount: '{v}'" for v in values[7:]]
    changes = result.changes[result.changes["old_value"] == "$30.00"].iloc[0]
    assert (changes["new_value"], changes["rule"]) == ("30.00", "number format")


def test_several_signs_for_one_currency(clean):
    result = clean("Price: {type: decimal number, currency: [Rs, Rs., ₹, INR]}", ["Rs 5", "Rs. 5", "rs.5", "₹5", "5 INR"])
    assert outcome(result, "Price") == ["5"] * 5


def test_without_a_currency_setting_signs_are_still_rejected(clean):
    assert outcome(clean("Price: decimal number", ["$5"]), "Price") == ["Price is not a plain number: '$5'"]


@pytest.mark.parametrize("style, good, bad", [
    ("1,234.56", {"1,234.56": "1234.56", "1234.56": "1234.56", "12,345,678": "12345678", "-1,000": "-1000"},
     ["1,23", "12,34.5", "1.234,56", "1,234,56", ",234"]),
    ("1,23,456.78", {"1,23,456.78": "123456.78", "12,34,567": "1234567", "1,234": "1234", "99": "99"},
     ["123,456", "1,2,345"]),
    ("1.234,56", {"1.234,56": "1234.56", "1.234": "1234", "0,5": "0.5", "10,5": "10.5"},
     ["10.5", "1,234.56", "1.23"]),
    ("1 234,56", {"1 234,56": "1234.56", "1\u00a0234\u00a0567": "1234567", "1234,5": "1234.5"},
     ["1 23", "1.234,56", "12.5"]),
])
def test_number_styles(clean, style, good, bad):
    result = outcome(clean(f'Price: {{type: decimal number, written_as: "{style}"}}', [*good, *bad]), "Price")
    assert result[:len(good)] == list(good.values())
    assert result[len(good):] == [f"Price is not a plain number written like {style}: '{v}'" for v in bad]


def test_real_number_cells_are_not_read_as_european_text(tmp_path):
    """1.234 typed as text means 1234 here, but a number cell holding 1.234 means 1.234."""
    (tmp_path / "in").mkdir()
    book = openpyxl.Workbook()
    for row in [["Unused", "Price"], ["a", 1.234], ["b", "1.234"], ["c", 12.5], ["d", "12.5"], ["e", 7]]:
        book.active.append(row)
    book.save(tmp_path / "in" / "a.xlsx")
    (tmp_path / "in" / "b.json").write_text('[{"Price": 1.234, "Unused": "f"}, {"Price": "1.234", "Unused": "g"}]')
    (tmp_path / "job.yaml").write_text(
        'input_folder: in\ncolumns:\n  Price: {type: decimal number, written_as: "1.234,56"}\n  Unused: text\n')
    result = clean_folder(load_settings(tmp_path / "job.yaml"), tmp_path)
    assert dict(zip(result.clean_text["Unused"], result.clean_text["Price"])) == {
        "a": "1.234", "b": "1234", "c": "12.5", "e": "7", "f": "1.234", "g": "1234"}
    assert list(result.rejected["Unused"]) == ["d"]


@pytest.mark.parametrize("style", NUMBER_STYLES)
def test_random_numbers_survive_being_written_in_each_style(style):
    """Write numbers with separate code, read them back and compare."""
    pick, read = random.Random(3), number_reader(style, ("$",))
    _, separator, point = NUMBER_STYLES[style]
    for _ in range(3000):
        whole, part = str(pick.randrange(10 ** pick.randint(1, 10))), str(pick.randrange(1000)) if pick.random() < .6 else ""
        groups, rest = [whole[-3:]], whole[:-3]
        size = 2 if style == "1,23,456.78" else 3
        while rest:
            groups, rest = [rest[-size:], *groups], rest[:-size]
        minus = pick.choice(["", "-"])
        sign = pick.choice(["", "$"])
        written = minus + sign + separator.join(groups) + (point + part if part else "")
        assert Decimal(read(written)) == Decimal(f"{minus}{whole}.{part or 0}"), written


# --- dates --------------------------------------------------------------------------

@pytest.mark.parametrize("order, values, expected", [
    ("day first", ["03/04/2024", "3-4-2024", "03.04.2024", "2024-04-03", "3 Apr 2024", "3-Apr-2024", "April 3, 2024",
                   "03/04/2024 14:30", "3/4/2024 2:30 PM", "2024-04-03T14:30:00"],
     ["2024-04-03"] * 7 + ["2024-04-03 14:30:00"] * 3),
    ("month first", ["03/04/2024", "2024-03-04", "Mar 4 2024", "4 March 2024"], ["2024-03-04"] * 4),
])
def test_dates_are_read_in_the_stated_order(clean, order, values, expected):
    assert outcome(clean(f"Date: {{type: date, order: {order}}}", values), "Date") == expected


def test_dates_that_would_need_a_guess_are_rejected(clean):
    result = clean("Date: date", ["03/04/2024", "25/12/2024", "2024-02-29"])
    message = "Date could be day first or month first; set 'order' in the settings: '%s'"
    assert outcome(result, "Date") == [message % "03/04/2024", message % "25/12/2024", "2024-02-29"]


@pytest.mark.parametrize("value, reason", [
    ("31/04/2024", "is not a real day first date"), ("04/25/2024", "is not a real day first date"),
    ("2023-02-29", "is not a real date"), ("03/04/24", "has a year of two digits"), ("45356", "is not a date"),
    ("5 Foo 2024", "is not a real date"), ("2024-04-03 25:00", "is not a real date"),
    ("2024-04-03 13:00 pm", "is not a date"), ("03/04-2024", "is not a date"), ("2024-04-03T10:00:00Z", "is not a date"),
    ("soon", "is not a date")])
def test_impossible_dates_are_rejected_with_a_reason(clean, value, reason):
    assert outcome(clean("Date: {type: date, order: day first}", [value]), "Date") == [f"Date {reason}: '{value}'"]


def test_random_dates_agree_with_pythons_own_parser():
    pick = random.Random(5)
    for _ in range(4000):
        day = datetime(1900, 1, 1) + timedelta(days=pick.randrange(70000), seconds=pick.randrange(86400))
        layout, order = pick.choice([
            ("%d/%m/%Y %H:%M:%S", "day first"), ("%m/%d/%Y %H:%M:%S", "month first"), ("%Y-%m-%d %H:%M:%S", None),
            ("%d %B %Y %H:%M:%S", None), ("%b %d, %Y %H:%M:%S", None), ("%m-%d-%Y %I:%M:%S %p", "month first")])
        assert read_date(day.strftime(layout), order) == day


def test_dates_become_real_excel_dates(tmp_path):
    (tmp_path / "in").mkdir()
    (tmp_path / "in" / "a.csv").write_text("Date,Seen\n03/04/2024,3 Jan 2024 08:15\n01/01/1850,\n")
    (tmp_path / "job.yaml").write_text(
        "input_folder: in\ncolumns:\n  Date: {type: date, order: day first}\n  Seen: date\n")
    assert main([str(tmp_path / "job.yaml")]) == 0
    sheet = openpyxl.load_workbook(tmp_path / "cleaned_data.xlsx")["Clean data"]
    assert (sheet["A2"].value, sheet["A2"].number_format) == (datetime(2024, 4, 3), "yyyy-mm-dd")
    assert (sheet["B2"].value, sheet["B2"].number_format) == (datetime(2024, 1, 3, 8, 15), "yyyy-mm-dd hh:mm:ss")
    assert (sheet["A3"].value, sheet["B3"].value) == ("1850-01-01", None)


def test_blank_dates_stay_blank(tmp_path):
    (tmp_path / "in").mkdir()
    (tmp_path / "in" / "a.csv").write_text("Item,Day,Seen,Never\nA,,,\nB,2024-01-05,2024-01-05 09:30,\nC,,,\n")
    (tmp_path / "job.yaml").write_text(
        "input_folder: in\ncolumns:\n  Item: text\n  Day: {type: date, min: 2024-01-01}\n  Seen: date\n  Never: date\n")
    assert main([str(tmp_path / "job.yaml")]) == 0
    sheet = openpyxl.load_workbook(tmp_path / "cleaned_data.xlsx")["Clean data"]
    assert [[cell.value for cell in row] for row in sheet.iter_rows(min_row=2)] == [
        ["A", None, None, None], ["B", datetime(2024, 1, 5), datetime(2024, 1, 5, 9, 30), None], ["C", None, None, None]]


# --- text ---------------------------------------------------------------------------

def test_listed_spellings_become_one(clean):
    result = clean("Country: {type: text, same_as: {United Kingdom: [UK, U.K.], Ireland: EIRE}}",
                   ["UK", "u.k.", "united  kingdom", "United Kingdom", "Eire", "France", "Ukraine", ""])
    assert outcome(result, "Country") == ["United Kingdom"] * 4 + ["Ireland", "France", "Ukraine", ""]
    assert list(result.changes["rule"]) == ["spelling"] * 4


def test_letter_case(clean):
    assert outcome(clean("Code: {letter_case: upper}", ["ab1", "AB1"]), "Code") == ["AB1", "AB1"]
    assert outcome(clean("Mail: {letter_case: lower}", ["A@B.com"]), "Mail") == ["a@b.com"]


def test_rows_that_are_equal_after_cleaning_are_duplicates(tmp_path):
    (tmp_path / "in").mkdir()
    (tmp_path / "in" / "a.csv").write_text("Date,Price,Country\n03/04/2024,$5.00,UK\n")
    (tmp_path / "in" / "b.csv").write_text("Date,Price,Country\n2024-04-03,5,United Kingdom\n")
    (tmp_path / "job.yaml").write_text("""\
input_folder: in
columns:
  Date: {type: date, order: day first}
  Price: {type: decimal number, currency: "$"}
  Country: {type: text, same_as: {United Kingdom: [UK]}}
""")
    result = clean_folder(load_settings(tmp_path / "job.yaml"), tmp_path)
    assert len(result.clean) == 1 and result.duplicates_removed == 1


# --- unusual values --------------------------------------------------------------------

def test_unusual_values_are_kept_and_listed_for_review(clean):
    result = clean("Quantity: {type: whole number, min: 1, max: 100}", ["0", "1", "100", "101", "-3", "", "x"])
    assert outcome(result, "Quantity")[:6] == ["0", "1", "100", "101", "-3", ""]
    assert review(result) == {
        "0": "Quantity is 0, below the lowest value 1", "3": "Quantity is 101, above the highest value 100",
        "4": "Quantity is -3, below the lowest value 1"}
    assert list(result.rejected["No"]) == ["6"]


def test_unusual_values_can_be_rejected_instead(clean):
    result = clean("Quantity: {type: whole number, min: 1, if_unusual: reject}", ["0", "5"])
    assert outcome(result, "Quantity") == ["Quantity is 0, below the lowest value 1", "5"]
    assert len(result.review) == 0


def test_date_limits(clean):
    result = clean("Date: {type: date, order: day first, min: 2024-01-01, max: 2024-12-31}",
                   ["31/12/2023", "01/01/2024", "31/12/2024", "01/01/2025"])
    assert review(result) == {"0": "Date is 2023-12-31, below the lowest value 2024-01-01",
                              "3": "Date is 2025-01-01, above the highest value 2024-12-31"}


def test_allowed_values_and_pattern(clean):
    result = clean("Size: {allowed: [S, M], letter_case: upper}", ["s", "M", "XL", ""])
    assert review(result) == {"2": "Size is not one of the allowed values: 'XL'"}
    result = clean('Code: {pattern: "[A-Z]{2}[0-9]+"}', ["AB1", "AB", "xAB1", "AB1x"])
    assert review(result) == {str(i): f"Code does not fit the pattern: '{v}'" for i, v in ((1, "AB"), (2, "xAB1"), (3, "AB1x"))}


def test_a_repeat_with_an_unusual_value_gives_both_reasons(tmp_path):
    (tmp_path / "in").mkdir()
    (tmp_path / "in" / "a.csv").write_text("Item,Quantity\nMug,0\nMug,0\n")
    (tmp_path / "job.yaml").write_text("input_folder: in\ncolumns:\n  Item: text\n  Quantity: {type: whole number, min: 1}\n")
    assert main([str(tmp_path / "job.yaml")]) == 0
    sheet = openpyxl.load_workbook(tmp_path / "cleaned_data.xlsx")["Review"]
    assert [sheet["A2"].value, sheet["A3"].value] == [
        "Quantity is 0, below the lowest value 1",
        "identical to a.csv row 2; Quantity is 0, below the lowest value 1"]
    assert sheet["E3"].fill.fgColor.rgb == "00FFE699" and sheet["D3"].fill.fill_type is None


def test_the_summary_counts_unusual_values(clean):
    result = clean("Quantity: {type: whole number, min: 1}", ["0", "2", "2.0", "x"])
    row = result.report.columns.set_index("Column").loc["Quantity"]
    assert (row["Unusual, to review"], row["Values rewritten"], row["Rejected: unusable"]) == (1, 1, 1)


# --- mistakes in the rules ----------------------------------------------------------------

@pytest.mark.parametrize("column, message", [
    ("A: {type: text, min: 1}", "'min' of column 'A' only works with the type whole number or decimal number or date"),
    ("A: {type: date, currency: $}", "'currency' of column 'A' only works with the type whole number or decimal number"),
    ("A: {type: whole number, min: ten}", "'min' of column 'A' must be a plain number, not 'ten'"),
    ("A: {type: date, max: 31/12/2024}", "'max' of column 'A' must be a date like 2024-12-31, not '31/12/2024'"),
    ("A: {type: whole number, min: 5, max: 1}", "'min' of column 'A' is larger than 'max'"),
    ("A: {type: date, order: day}", "'order' of column 'A' must be one of: day first, month first; not 'day'"),
    ("A: {type: whole number, written_as: '1.234.56'}", "Did you mean"),
    ("A: {same_as: {UK: [GB], France: [gb]}}", "gives 'gb' two meanings: 'UK' and 'France'"),
    ("A: {pattern: '['}", "'pattern' of column 'A' is not a valid pattern"),
    ("A: {type: whole number, currency: '-'}", "cannot contain digits, + or -"),
    ("A: {type: whole number, if_unusual: reject}", "'if_unusual' of column 'A' needs min, max, allowed or pattern"),
])
def test_mistakes_in_rules_are_explained(tmp_path, column, message):
    path = tmp_path / "job.yaml"
    path.write_text(f"input_folder: in\ncolumns:\n  {column}\n")
    with pytest.raises(PipelineError) as error:
        load_settings(path)
    assert "line 3: " in str(error.value) and message in str(error.value)


def test_check_says_what_the_rules_do(tmp_path, capsys):
    (tmp_path / "in").mkdir()
    (tmp_path / "in" / "a.json").write_text(json.dumps([{"Date": "1 May 2024", "Price": 1, "Country": "UK"}]))
    (tmp_path / "job.yaml").write_text("""\
input_folder: in
columns:
  Date: {type: date, order: day first, min: 2024-01-01}
  Price: {type: decimal number, currency: "$", written_as: "1,234.56", min: 0, max: 1000, if_unusual: reject}
  Country: {same_as: {United Kingdom: [UK]}}
""")
    assert main(["check", str(tmp_path / "job.yaml")]) == 0
    shown = capsys.readouterr().out
    for line in ["reads 03/04/2024 as 3 April 2024", "expects at least 2024-01-01; other values go to Review",
                 "removes the sign $; any other currency is rejected", "reads numbers written like 1,234.56",
                 "expects at least 0 and at most 1000; other values go to Rejected", "writes UK as United Kingdom"]:
        assert line in shown
