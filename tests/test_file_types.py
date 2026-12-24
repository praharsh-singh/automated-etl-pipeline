"""Every supported file type must give the same result, and unusable files must say why."""
import csv
import json
import re
import zipfile
from dataclasses import replace
from datetime import datetime
from pathlib import Path

import openpyxl
import pytest

from etl_cleaner import load
from etl_cleaner.errors import PipelineError
from etl_cleaner.pipeline import clean_folder, run
from etl_cleaner.settings import TEXT, Column, Settings
from samples import SALES

DATA = Path(__file__).parent / "data"
COLUMNS = SALES.column_names
ROW = ["1", "Hub", "Tech", "2", "10.5"]


@pytest.fixture
def folder(tmp_path):
    (tmp_path / SALES.input_folder).mkdir(exist_ok=True)
    return tmp_path / SALES.input_folder


def save_workbook(path, sheets):
    """sheets: name -> list of rows"""
    book = openpyxl.Workbook()
    book.remove(book.active)
    for name, rows in sheets.items():
        sheet = book.create_sheet(name)
        for row in rows:
            sheet.append(row)
    book.save(path)
    return path


def number_if_possible(text):
    try:
        value = float(text)
    except ValueError:
        return text or None
    return int(value) if value.is_integer() else value


def convert(source, target):
    """Save one of the sample CSV files as another type."""
    with open(source, newline="", encoding="utf-8") as handle:
        header, *rows = list(csv.reader(handle))
    kind = target.suffix
    if kind == ".xlsx":
        save_workbook(target, {"Sales": [header] + [[number_if_possible(c) for c in row] for row in rows]})
    elif kind == ".json":
        target.write_text(json.dumps([dict(zip(header, map(number_if_possible, row))) for row in rows]))
    elif kind == ".jsonl":
        target.write_text("\n".join(json.dumps(dict(zip(header, row))) for row in rows))
    else:
        separator = {".tsv": "\t", ".txt": "|", ".csv": ";"}[kind]
        with open(target, "w", newline="", encoding="utf-16" if kind == ".tsv" else "utf-8") as handle:
            csv.writer(handle, delimiter=separator).writerows([header] + rows)
    source.unlink()


def values(table):
    return [tuple(row) for row in table[COLUMNS].itertuples(index=False)]


@pytest.mark.parametrize("january, february", [
    (".xlsx", ".xlsx"), (".json", ".json"), (".jsonl", ".jsonl"), (".tsv", ".txt"), (".csv", ".csv"),
    (".xlsx", ".json"),
])
def test_sample_gives_the_same_result_in_every_type(sample_data, january, february):
    expected = clean_folder(SALES, sample_data)
    folder = sample_data / SALES.input_folder
    convert(folder / "january_sales.csv", folder / f"january{january}")
    convert(folder / "february_sales.csv", folder / f"february{february}")
    result = clean_folder(SALES, sample_data)
    assert (len(result.clean), len(result.rejected), result.duplicates_removed) == (69, 17, 14)
    assert values(result.clean) == values(expected.clean)


# --- Excel input -------------------------------------------------------------

def test_every_sheet_is_read_as_its_own_source(tmp_path, folder):
    save_workbook(folder / "a.xlsx", {
        "Jan": [COLUMNS, ["1", "Hub", "Tech", 2, 10.5]], "Blank": [],
        "Feb": [COLUMNS[::-1], [5, 1, "Tech", "Mat", "2"], [], [6, 1, "Tech", "Mat", "3"]]})
    result = clean_folder(SALES, tmp_path)
    assert result.rows_per_source == {"a.xlsx [Jan]": 1, "a.xlsx [Feb]": 2}
    assert list(zip(result.clean["source_file"], result.clean["source_row"])) == [
        ("a.xlsx [Jan]", 2), ("a.xlsx [Feb]", 2), ("a.xlsx [Feb]", 4)]
    assert result.not_read == ["a.xlsx [Blank] (empty sheet)"]


def test_overlapping_sheets_do_not_double_count(tmp_path, folder):
    line = ["A1", "Mug", "Tech", 1, 2]
    save_workbook(folder / "a.xlsx", {"2010": [COLUMNS, line, line], "2011": [COLUMNS, line, line]})
    result = clean_folder(replace(SALES, id_column=None), tmp_path)
    assert len(result.clean) == 2 and result.duplicates_removed == 2


def test_excel_values_read_as_the_user_sees_them(tmp_path, folder):
    path = save_workbook(folder / "a.xlsx", {"S": [["ID", "Value"], [123, 0.1 + 0.2], [7, 1200.0],
                                                    [8, datetime(2024, 3, 5)], [9, datetime(2024, 3, 5, 14, 30)],
                                                    [10, True], [1e20, 1.5e-7]]})
    book = openpyxl.load_workbook(path)
    book["S"]["A2"].number_format = "00000"
    book.save(path)
    settings = Settings(input_folder=SALES.input_folder, columns=(Column("ID", TEXT), Column("Value", TEXT)))
    result = clean_folder(settings, tmp_path)
    assert list(result.clean["ID"]) == ["00123", "7", "8", "9", "10", "100000000000000000000"]
    assert list(result.clean["Value"]) == [
        "0.3", "1200", "2024-03-05", "2024-03-05 14:30:00", "TRUE", "0.00000015"]


def test_excel_errors_are_rejected_even_in_text_columns(tmp_path, folder):
    save_workbook(folder / "a.xlsx", {"S": [COLUMNS, ["#N/A", "Hub", "Tech", 2, 1], ["1", "Hub", "Tech", 2, "#DIV/0!"]]})
    result = clean_folder(SALES, tmp_path)
    assert list(result.rejected["reason"]) == [
        "Transaction ID is an Excel error: '#N/A'", "Unit Price is an Excel error: '#DIV/0!'"]


def test_formulas_without_saved_results_stop_the_run(tmp_path, folder):
    save_workbook(folder / "a.xlsx", {"S": [COLUMNS, ["1", "Hub", "Tech", 2, "=5*2"]]})
    with pytest.raises(PipelineError, match=r"a.xlsx \[S\]: has formulas without saved results"):
        clean_folder(SALES, tmp_path)


def edit_sheet_xml(path, pattern, replacement):
    with zipfile.ZipFile(path) as archive:
        files = {name: archive.read(name) for name in archive.namelist()}
    name = "xl/worksheets/sheet1.xml"
    files[name], count = re.subn(pattern, replacement, files[name])
    assert count == 1
    with zipfile.ZipFile(path, "w") as archive:
        for name, data in files.items():
            archive.writestr(name, data)


def test_formulas_with_saved_results_use_the_result(tmp_path, folder):
    path = save_workbook(folder / "a.xlsx", {"S": [COLUMNS, ["1", "Hub", "Tech", 2, "=5*2"]]})
    edit_sheet_xml(path, rb"</f><v ?/>|</f><v></v>", b"</f><v>10</v>")
    assert list(clean_folder(SALES, tmp_path).clean["Unit Price"]) == [10.0]


def test_text_formula_with_an_empty_result_is_just_a_blank(tmp_path, folder):
    path = save_workbook(folder / "a.xlsx", {"S": [COLUMNS, ["1", "=IF(1=1,\"\",\"x\")", "Tech", 2, 10]]})
    edit_sheet_xml(path, rb'<c r="B2"[^>]*>(<f>[^<]*</f>)<v ?/?>(</v>)?</c>', rb'<c r="B2" t="str">\1<v></v></c>')
    assert list(clean_folder(SALES, tmp_path).clean["Product Name"]) == [""]


def test_wrong_sheet_size_in_the_file_does_not_cut_rows_off(tmp_path, folder):
    path = save_workbook(folder / "a.xlsx", {"S": [COLUMNS] + [[str(i), "Hub", "Tech", 2, 10] for i in range(5)]})
    edit_sheet_xml(path, rb'<dimension ref="[^"]*"', b'<dimension ref="A1"')
    assert len(clean_folder(SALES, tmp_path).clean) == 5


def test_hidden_sheet_problem_says_the_sheet_is_hidden(tmp_path, folder):
    path = save_workbook(folder / "a.xlsx", {"S": [COLUMNS, ROW], "Lookup": [["x"], ["y"]]})
    book = openpyxl.load_workbook(path)
    book["Lookup"].sheet_state = "hidden"
    book.save(path)
    with pytest.raises(PipelineError, match=r"a.xlsx \[Lookup\]: missing column .* \(this sheet is hidden\)"):
        clean_folder(SALES, tmp_path)


def test_old_xls_format(tmp_path, folder):
    """The file was made with LibreOffice. It has a formatted ID, dates, an error and an empty sheet."""
    (folder / "old_format.xls").write_bytes((DATA / "old_format.xls").read_bytes())
    result = clean_folder(SALES, tmp_path)
    assert values(result.clean_text) == [
        ("00123", "Hub", "2024-03-05", "2", "10.5"), ("A7", "Mat", "2024-03-05 14:30:00", "1", "0.3"),
        ("9", "Pen", "Tech", "4", "7")]
    assert list(result.rejected["reason"]) == ["Unit Price is an Excel error: '#DIV/0!'"]
    assert result.not_read == ["old_format.xls [Empty] (empty sheet)"]


def test_excel_lock_file_is_ignored(tmp_path, folder):
    save_workbook(folder / "a.xlsx", {"S": [COLUMNS, ROW]})
    (folder / "~$a.xlsx").write_bytes(b"lock")
    result = clean_folder(SALES, tmp_path)
    assert len(result.clean) == 1 and result.not_read == []


# --- text files --------------------------------------------------------------

def test_blank_extra_columns_are_ignored_but_never_data(tmp_path, folder):
    (folder / "a.csv").write_text(",".join(COLUMNS) + ",,\n" + ",".join(ROW) + ",, \n")
    assert len(clean_folder(SALES, tmp_path).clean) == 1
    (folder / "a.csv").write_text(",".join(COLUMNS) + ",,\n" + ",".join(ROW) + ",,note\n")
    with pytest.raises(PipelineError, match="a.csv: column 7 has data but no header"):
        clean_folder(SALES, tmp_path)


def test_separator_is_found_even_when_values_contain_commas(tmp_path, folder):
    (folder / "a.csv").write_text(";".join(COLUMNS) + "\n1;Hub, black, large, new, boxed;Tech;2;10,5\n")
    result = clean_folder(SALES, tmp_path)
    assert list(result.rejected["reason"]) == ["Unit Price is not a plain number: '10,5'"]


# --- JSON --------------------------------------------------------------------

def test_json_keeps_numbers_as_written_and_fills_missing_values(tmp_path, folder):
    (folder / "a.json").write_text(
        '{"exported": "2024", "orders": ['
        '{"Transaction ID": 1, "Product Name": null, "Category": true, "Quantity Ordered": 2, "Unit Price": 10.50},'
        '{"Transaction ID": "02", "Quantity Ordered": 1, "Unit Price": 3}]}')
    result = clean_folder(SALES, tmp_path)
    assert values(result.clean_text) == [("1", "", "true", "2", "10.50"), ("02", "", "", "1", "3")]
    assert list(result.clean["source_row"]) == [1, 2]


@pytest.mark.parametrize("name, text, message", [
    ("a.json", '[{"Transaction ID": 1, "Customer": {"name": "x"}}]', "a.json: record 1 has nested data in 'Customer'"),
    ("a.json", '{"a": [], "b": []}', "a.json: expected one list of records, found 2"),
    ("a.json", '[{"Unit Price": 1, "Unit Price": 2}]', "'Unit Price' appears twice in one record"),
    ("a.json", "[1, 2]", "a.json: record 1 is not a set of named values"),
    ("a.json", "[]", "a.json: has no records"),
    ("a.json", "{broken", "a.json: is not valid JSON"),
    ("a.jsonl", '{"Transaction ID": 1}\n{broken', "a.jsonl: line 2 is not valid JSON"),
])
def test_unusable_json_says_why(tmp_path, folder, name, text, message):
    (folder / name).write_text(text)
    with pytest.raises(PipelineError) as error:
        clean_folder(SALES, tmp_path)
    assert message in str(error.value)


# --- files that are not what they seem ---------------------------------------

@pytest.mark.parametrize("name, content, message", [
    ("a.xlsx", b"not a workbook", "a.xlsx: is not a readable Excel file"),
    ("a.xlsx", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 600, "a.xlsx: is not a readable Excel file"),
    ("a.xls", b"<html><table></table></html>", "a.xls: is not a readable Excel file"),
    ("a.csv", "Transaction ID,Price £\n".encode("cp1252"), "a.csv: is not UTF-8 text"),
])
def test_disguised_or_damaged_files_are_named(tmp_path, folder, capsys, name, content, message):
    (folder / name).write_bytes(content)
    assert run(SALES, tmp_path) == 1
    shown = capsys.readouterr().err
    assert message in shown and "Traceback" not in shown
    assert not (tmp_path / SALES.clean_file).exists()


def test_every_truncated_workbook_is_named(tmp_path, folder):
    whole = save_workbook(tmp_path / "whole.xlsx", {"S": [COLUMNS] + [ROW] * 50}).read_bytes()
    for size in range(0, len(whole), max(1, len(whole) // 40)):
        (folder / "a.xlsx").write_bytes(whole[:size])
        with pytest.raises(PipelineError, match="a.xlsx"):
            clean_folder(SALES, tmp_path)


# --- Excel output ------------------------------------------------------------

EXCEL = replace(SALES, clean_file="clean.xlsx", rejected_file="rejected.xlsx",
                changes_file="changes.xlsx", review_file="review.xlsx")


def read_sheet(path):
    return [[cell.value for cell in row] for row in openpyxl.load_workbook(path).active.iter_rows()]


def test_excel_output_has_text_ids_real_numbers_and_no_formulas(tmp_path, folder):
    (folder / "a.csv").write_text(",".join(COLUMNS) + "\n00123,=1+1,,2,10.50\n")
    assert run(EXCEL, tmp_path) == 0
    assert read_sheet(tmp_path / "clean.xlsx") == [
        COLUMNS + ["source_file", "source_row"], ["00123", "=1+1", None, 2, 10.5, "a.csv", 2]]
    sheet = openpyxl.load_workbook(tmp_path / "clean.xlsx").active
    assert sheet["B2"].data_type == "s"


def test_excel_output_matches_csv_output_on_the_sample(sample_data):
    assert run(SALES, sample_data) == 0 and run(EXCEL, sample_data) == 0
    for name in ("clean", "rejected", "changes", "review"):
        source = SALES.clean_file if name == "clean" else f"{name}.csv"
        with open(sample_data / source, newline="", encoding="utf-8") as handle:
            expected = [[number_if_possible(v) for v in row] for row in csv.reader(handle)]
        got = [[number_if_possible(str(v or "")) for v in row] for row in read_sheet(sample_data / f"{name}.xlsx")]
        assert got == expected


@pytest.mark.parametrize("limit, value, product, message", [
    ("EXCEL_MAX_ROWS", 2, "Hub", "do not fit in an Excel sheet"),
    ("EXCEL_MAX_TEXT", 20, "x" * 21, "longer than Excel allows"),
    ("EXCEL_MAX_ROWS", 100, "a\x07b", "control character"),
])
def test_data_excel_cannot_hold_stops_the_run(tmp_path, folder, monkeypatch, capsys, limit, value, product, message):
    monkeypatch.setattr(load, limit, value)
    (folder / "a.csv").write_text(",".join(COLUMNS) + f"\n1,{product},T,2,1\n2,Hub,T,2,1\n")
    assert run(EXCEL, tmp_path) == 1
    shown = capsys.readouterr().err
    assert "clean.xlsx: " in shown and message in shown and "Traceback" not in shown
    assert sorted(p.name for p in tmp_path.iterdir()) == [SALES.log_file, SALES.input_folder]
