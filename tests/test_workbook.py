"""The workbook to hand over must hold the same data as the plain files, and be ready to read."""
import csv
import re
import zipfile
from dataclasses import replace

import openpyxl
import pytest

from etl_cleaner import workbook
from etl_cleaner.pipeline import run
from etl_cleaner.settings import DECIMAL, TEXT, WHOLE, Column, Settings
from samples import SALES

ORDERS = Settings(input_folder=SALES.input_folder, columns=(
    Column("Order ID", TEXT, required=True), Column("Item", TEXT),
    Column("Quantity", WHOLE, required=True), Column("Price", DECIMAL, required=True),
))
HEADER = "Order ID,Item,Quantity,Price\n"
DATA_FILES = [ORDERS.clean_file, ORDERS.rejected_file, ORDERS.changes_file, ORDERS.review_file]


def load(folder, settings=ORDERS):
    return openpyxl.load_workbook(folder / settings.workbook_file)


def rows(sheet):
    return [["" if cell.value is None else cell.value for cell in row] for row in sheet.iter_rows()]


def read(path):
    with open(path, newline="", encoding="utf-8") as handle:
        return list(csv.reader(handle))


def test_one_file_with_every_list(tmp_path, write_input):
    write_input("a.csv", HEADER + "001,Mug,2,18.5\n001,Tea,1,4\n002, Pot ,x,$30.00\n003,Cup,1,7.25\n003,Cup,1,7.25\n")
    assert run(ORDERS, tmp_path) == 0
    assert not any((tmp_path / name).exists() for name in DATA_FILES)
    book = load(tmp_path)
    assert book.sheetnames == ["Summary", "Clean data", "Rejected", "Review", "Changes", "Row sources"]
    assert rows(book["Clean data"]) == [
        ["Order ID", "Item", "Quantity", "Price"],
        ["001", "Mug", 2, 18.5], ["001", "Tea", 1, 4], ["003", "Cup", 1, 7.25], ["003", "Cup", 1, 7.25]]
    assert rows(book["Rejected"]) == [
        ["Problem", "Source file", "Source row", "Order ID", "Item", "Quantity", "Price"],
        ["Quantity is not a plain number: 'x'; Price is not a plain number: '$30.00'", "a.csv", 4,
         "002", " Pot ", "x", "$30.00"]]
    assert rows(book["Review"])[1] == ["identical to a.csv row 5", "a.csv", 6, "003", "Cup", "1", "7.25"]
    assert rows(book["Row sources"]) == [
        ["Row in Clean data", "Order ID", "Source file", "Source row"],
        [2, "001", "a.csv", 2], [3, "001", "a.csv", 3], [4, "003", "a.csv", 5], [5, "003", "a.csv", 6]]


def test_workbook_agrees_with_the_plain_files_on_the_sample(sample_data):
    assert run(SALES, sample_data) == 0
    book = load(sample_data, SALES)

    def as_text(table):
        return [[str(float(v)) if re.fullmatch(r"-?[0-9.]+", str(v)) else str(v) for v in row] for row in table]

    clean = as_text(read(sample_data / SALES.clean_file)[1:])
    assert as_text(rows(book["Clean data"])[1:]) == [row[:5] for row in clean]
    assert [row[2:] for row in as_text(rows(book["Row sources"])[1:])] == [row[5:] for row in clean]
    rejected = read(sample_data / SALES.rejected_file)[1:]
    assert as_text(rows(book["Rejected"])[1:]) == as_text([[r[7], r[5], r[6], *r[:5]] for r in rejected])
    assert as_text(rows(book["Changes"])[1:]) == as_text(read(sample_data / SALES.changes_file)[1:])


def test_values_that_caused_the_rejection_are_marked(tmp_path, write_input):
    write_input("a.csv", HEADER + "1,Mug,x,\n2,Mug,1,$5\n")
    run(ORDERS, tmp_path)
    sheet = load(tmp_path)["Rejected"]
    marked = {cell.coordinate for row in sheet.iter_rows(min_row=2) for cell in row
              if cell.fill.fgColor.rgb == workbook.BAD_CELL.fgColor.rgb}
    assert marked == {"F2", "G2", "G3"}


def test_conflicting_rows_have_their_id_marked(tmp_path, write_input):
    write_input("a.csv", HEADER + "1,Mug,1,5\n1,Mug,2,5\n")
    run(replace(ORDERS, id_column="Order ID"), tmp_path)
    sheet = load(tmp_path)["Rejected"]
    assert [sheet["D2"].fill.fgColor.rgb, sheet["D3"].fill.fgColor.rgb] == [workbook.BAD_CELL.fgColor.rgb] * 2
    assert sheet["F2"].fill.fill_type is None


@pytest.mark.parametrize("prices, number_format", [
    (["4", "18.5"], "#,##0.00"), (["4", "0.0375"], "#,##0.0000"), (["4", "5"], "#,##0.00")])
def test_decimals_line_up(tmp_path, write_input, prices, number_format):
    write_input("a.csv", HEADER + "".join(f"{i},Mug,1,{p}\n" for i, p in enumerate(prices)))
    run(ORDERS, tmp_path)
    assert {cell.number_format for cell in load(tmp_path)["Clean data"]["D"][1:]} == {number_format}


def test_text_is_never_a_formula_and_ids_get_no_warning_triangle(tmp_path, write_input):
    write_input("a.csv", HEADER + "001,=1+1,1,5\n")
    run(ORDERS, tmp_path)
    sheet = load(tmp_path)["Clean data"]
    assert sheet["B2"].value == "=1+1" and sheet["B2"].data_type == "s"
    with zipfile.ZipFile(tmp_path / ORDERS.workbook_file) as archive:
        xml = archive.read("xl/worksheets/sheet2.xml").decode()
    assert '<ignoredError sqref="A1:D2" numberStoredAsText="1"/>' in xml
    assert xml.index("<pageSetup") < xml.index("<ignoredErrors>") < xml.index("</worksheet>")


def test_summary_links_lead_to_the_right_sheets(tmp_path, write_input):
    write_input("a.csv", HEADER + "1,Mug,1,5\n")
    run(ORDERS, tmp_path)
    book = load(tmp_path)
    links = {cell.value: cell.hyperlink.location for row in book["Summary"].iter_rows() for cell in row if cell.hyperlink}
    assert links == {name: f"'{name}'!A1" for name in ("Changes", "Rejected", "Clean data", "Review")}
    assert set(links) <= set(book.sheetnames)


def test_empty_lists_say_so(tmp_path, write_input):
    write_input("a.csv", HEADER + "1,Mug,1,x\n")
    assert run(ORDERS, tmp_path) == 0
    book = load(tmp_path)
    assert [book[name]["A2"].value for name in ("Clean data", "Review")] == ["No rows", "No rows"]


def test_client_columns_named_like_the_added_ones(tmp_path, write_input):
    names = ("Source file", "Source row", "Problem", "Row in Clean data")
    settings = Settings(input_folder=SALES.input_folder, columns=tuple(Column(n, TEXT, required=True) for n in names))
    write_input("a.csv", ",".join(names) + "\nf,r,p,c\nf,r,p,\n")
    assert run(settings, tmp_path) == 0
    book = load(tmp_path)
    assert rows(book["Clean data"]) == [list(names), ["f", "r", "p", "c"]]
    assert rows(book["Rejected"])[1][3:] == ["f", "r", "p", ""]
    assert rows(book["Rejected"])[0][:3] == ["Problem (added)", "Source file (added)", "Source row (added)"]


@pytest.mark.parametrize("item, limit, message", [
    ("Mug", 1, "there are 2 rows to list and the limit is 1"),
    ("a\x07b", 100, "'Item' has a control character"),
    ("x" * 32768, 100, "'Item' has a value longer than Excel allows"),
])
def test_data_that_does_not_fit_goes_to_separate_files(tmp_path, write_input, monkeypatch, capsys, item, limit, message):
    monkeypatch.setattr(workbook, "MAX_ROWS", limit)
    write_input("a.csv", HEADER + f"1,{item},1,5\n2,Tea,1,5\n")
    assert run(ORDERS, tmp_path) == 0
    book = load(tmp_path)
    assert book.sheetnames == ["Summary"]
    assert ORDERS.clean_file in {cell.value for cell in book["Summary"]["C"]}
    assert [row[1] for row in read(tmp_path / ORDERS.clean_file)[1:]] == [item, "Tea"]
    assert message in capsys.readouterr().err


def test_separate_files_from_an_earlier_run_are_pointed_out(tmp_path, write_input, capsys):
    write_input("a.csv", HEADER + "1,Mug,1,5\n")
    run(replace(ORDERS, separate_files=True), tmp_path)
    assert "OLD FILE" not in capsys.readouterr().err
    run(ORDERS, tmp_path)
    shown = capsys.readouterr().err
    assert all(f"OLD FILE: {name} is from an earlier run" in shown for name in DATA_FILES)
