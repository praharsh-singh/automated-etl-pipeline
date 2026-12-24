"""Repeated rows and shared IDs."""
from dataclasses import replace

import pytest

from etl_cleaner.pipeline import clean_folder, run
from etl_cleaner.settings import DECIMAL, TEXT, WHOLE, Column, Settings
from samples import SALES

HEADER = "Transaction ID,Product Name,Category,Quantity Ordered,Unit Price\n"
LINES = Settings(input_folder=SALES.input_folder, columns=(
    Column("Invoice", TEXT, required=True), Column("Product"),
    Column("Quantity", WHOLE, required=True), Column("Price", DECIMAL, required=True),
))
LINES_HEADER = "Invoice,Product,Quantity,Price\n"


def origins(table):
    return list(zip(table["source_file"], table["source_row"]))


# --- every row has its own ID -----------------------------------------------

def test_with_ids_identical_rows_are_removed_everywhere(tmp_path, write_input):
    write_input("a.csv", HEADER + "1,Hub,Tech,2,113\n1, Hub ,Tech,2.0,113.00\n")
    write_input("b.csv", HEADER + "1,Hub,Tech,2,113.0\n")
    result = clean_folder(SALES, tmp_path)
    assert origins(result.clean) == [("a.csv", 2)]
    assert result.duplicates_removed == 2


def test_same_id_with_different_values_is_a_conflict(tmp_path, write_input):
    write_input("a.csv", HEADER + "1,Hub,Tech,2,10\n1,Hub,Tech,3,10\n2,Mat,Tech,1,5\n")
    write_input("b.csv", HEADER + "1,Hub,Tech,4,10\n")
    result = clean_folder(SALES, tmp_path)
    assert list(result.clean["Transaction ID"]) == ["2"]
    assert list(result.rejected["reason"]) == [
        "same Transaction ID as a.csv row 3 and 1 more but different values",
        "same Transaction ID as a.csv row 2 and 1 more but different values",
        "same Transaction ID as a.csv row 2 and 1 more but different values",
    ]


def test_conflicts_can_be_kept_and_listed_for_review(tmp_path, write_input):
    write_input("a.csv", HEADER + "1,Hub,Tech,2,10\n1,Hub,Tech,3,10\n")
    result = clean_folder(replace(SALES, reject_id_conflicts=False), tmp_path)
    assert len(result.clean) == 2 and len(result.rejected) == 0
    assert list(result.review["reason"]) == [
        "same Transaction ID as a.csv row 3 but different values",
        "same Transaction ID as a.csv row 2 but different values",
    ]


def test_bad_copy_does_not_cause_a_conflict_or_push_out_the_good_one(tmp_path, write_input):
    write_input("a.csv", HEADER + "1,Hub,Tech,five,10\n1,Hub,Tech,3,10\n")
    result = clean_folder(SALES, tmp_path)
    assert origins(result.clean) == [("a.csv", 3)]
    assert list(result.rejected["reason"]) == [
        "Quantity Ordered is not a plain number: 'five' (valid copy kept: a.csv row 3)"]


def test_a_conflicting_row_is_never_called_a_valid_copy(tmp_path, write_input):
    write_input("a.csv", HEADER + "1,Hub,Tech,,10\n1,Hub,Tech,3,10\n1,Hub,Tech,4,10\n")
    result = clean_folder(SALES, tmp_path)
    assert len(result.clean) == 0
    assert result.rejected["reason"].iloc[0] == "Quantity Ordered is blank"


# --- rows have no ID of their own -------------------------------------------

def test_overlapping_files_do_not_double_count(tmp_path, write_input):
    write_input("a.csv", LINES_HEADER + "A1,Mug,1,2\nA2,Mug,1,2\n")
    write_input("b.csv", LINES_HEADER + "A2,Mug,1,2\nA3,Mug,1,2\n")
    result = clean_folder(LINES, tmp_path)
    assert origins(result.clean) == [("a.csv", 2), ("a.csv", 3), ("b.csv", 3)]
    assert len(result.review) == 0


def test_repeats_inside_one_file_are_kept_and_listed(tmp_path, write_input):
    write_input("a.csv", LINES_HEADER + "A1,Mug,1,2\nA1,Mug,1,2\n")
    result = clean_folder(LINES, tmp_path)
    assert len(result.clean) == 2 and result.duplicates_removed == 0
    assert origins(result.review) == [("a.csv", 3)]
    assert list(result.review["reason"]) == ["identical to a.csv row 2"]


@pytest.mark.parametrize("copies_in_a, copies_in_b, kept", [(2, 2, 2), (1, 3, 3), (3, 1, 3), (0, 2, 2)])
def test_copies_kept_is_the_most_in_any_one_file(tmp_path, write_input, copies_in_a, copies_in_b, kept):
    write_input("a.csv", LINES_HEADER + "A1,Mug,1,2\n" * copies_in_a)
    write_input("b.csv", LINES_HEADER + "A1,Mug,1,2\n" * copies_in_b)
    result = clean_folder(LINES, tmp_path)
    assert len(result.clean) == kept
    assert len(result.review) == kept - 1


def test_repeats_inside_one_file_can_be_removed(tmp_path, write_input):
    write_input("a.csv", LINES_HEADER + "A1,Mug,1,2\nA1,Mug,1,2\n")
    result = clean_folder(replace(LINES, remove_repeats_within_file=True), tmp_path)
    assert len(result.clean) == 1 and len(result.review) == 0


# --- an order number is not a row ID ----------------------------------------

ORDER = LINES_HEADER + "A1,Mug,1,2\nA1,Kettle,1,30\nA1,Mug,3,2\nA2,Mug,1,2\n"


def test_an_order_with_several_items_is_kept_whole(tmp_path, write_input, capsys):
    write_input("a.csv", ORDER)
    result = clean_folder(LINES, tmp_path)
    assert len(result.clean) == 4 and len(result.rejected) == 0 and len(result.review) == 0
    assert run(LINES, tmp_path) == 0
    assert "CHECK" not in capsys.readouterr().err


def test_using_an_order_number_as_row_id_gives_a_warning(tmp_path, write_input, capsys):
    write_input("a.csv", ORDER)
    assert run(replace(LINES, id_column="Invoice"), tmp_path) == 0
    warning = capsys.readouterr().err
    assert "CHECK: 3 rejected rows share a value in 'Invoice'" in warning
    assert "remove row_id from the settings" in warning
