"""The report must agree with the files it describes."""
import csv

import openpyxl

from etl_cleaner.pipeline import clean_folder, run
from etl_cleaner.settings import SALES

HEADER = "Transaction ID,Product Name,Category,Quantity Ordered,Unit Price\n"


def cells(path):
    return [[c.value for c in row if c.value is not None] for row in openpyxl.load_workbook(path).active.iter_rows()]


def count_rows(path):
    with open(path, newline="", encoding="utf-8") as handle:
        return sum(1 for _ in csv.reader(handle)) - 1


def test_sample_report(sample_data):
    assert run(SALES, sample_data) == 0
    rows = cells(sample_data / SALES.report_file)
    for expected in [
        ["Rows read", 100, "raw_corporate_reports"],
        ["Duplicate rows removed", 14, "changes.csv"],
        ["Rows rejected", 17, "rejected.csv"],
        ["Clean rows", 69, "production_cleaned_sales_data.csv"],
        ["february_sales.csv", 50, 4, 8, 38],
        ["january_sales.csv", 50, 10, 9, 31],
        ["Product Name", "text", "no", 11, 0, 0, 0, 0],
        ["Quantity Ordered", "whole number", "yes", 0, 0, 8, 2, 0],
        ["Unit Price", "decimal number", "yes", 0, 0, 7, 1, 0],
        ["6 of the 17 rejected rows have a valid copy in the clean file, so 11 rejected rows still need fixing."],
    ]:
        assert expected in rows


def test_report_totals_match_the_files(sample_data):
    run(SALES, sample_data)
    totals = {row[0]: row[1] for row in cells(sample_data / SALES.report_file) if len(row) == 3}
    assert totals["Rows rejected"] == count_rows(sample_data / SALES.rejected_file)
    assert totals["Clean rows"] == count_rows(sample_data / SALES.clean_file)
    assert totals["Clean rows worth a review"] == count_rows(sample_data / SALES.review_file)
    assert (totals["Cells changed"] + totals["Headers cleaned"] + totals["Duplicate rows removed"]
            == count_rows(sample_data / SALES.changes_file))
    assert totals["Rows read"] == totals["Clean rows"] + totals["Rows rejected"] + totals["Duplicate rows removed"]


def test_conflicts_and_unread_files_are_in_the_notes(tmp_path, write_input):
    write_input("a.csv", HEADER + "1,Hub,Tech,2,10\n1,Hub,Tech,3,10\n")
    write_input("scan.pdf", "x")
    notes = clean_folder(SALES, tmp_path).report.notes
    assert notes[0].startswith("2 rejected rows share a value in 'Transaction ID'")
    assert "Not read: scan.pdf" in notes


def test_wrapped_headings_and_long_notes_get_enough_height(tmp_path, write_input):
    write_input("a.csv", HEADER + "1,Hub,Tech,2,10\n")
    write_input("n" * 200 + ".pdf", "x")
    assert run(SALES, tmp_path) == 0
    sheet = openpyxl.load_workbook(tmp_path / SALES.report_file).active
    heights = {row[0].value: sheet.row_dimensions[row[0].row].height for row in sheet.iter_rows()}
    assert heights["Column"] == heights["Source"] == 32
    assert heights["Not read: " + "n" * 200 + ".pdf"] == 32
    assert next(h for text, h in heights.items() if text and text.startswith("Clean means")) == 16
