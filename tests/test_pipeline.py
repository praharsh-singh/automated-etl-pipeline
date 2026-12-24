"""Reading, checking and rejecting: the sample data, headers, numbers and settings."""
import csv
from dataclasses import replace
from decimal import Decimal, InvalidOperation
from pathlib import Path

import pytest

from etl_cleaner.pipeline import clean_folder
from etl_cleaner.settings import DECIMAL, TEXT, WHOLE, Column, Settings
from samples import SALES

REPO = Path(__file__).resolve().parent.parent
HEADER = "Transaction ID,Product Name,Category,Quantity Ordered,Unit Price\n"


def read(path):
    with open(path, newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def outputs(folder):
    """Every file next to the input folder, hidden ones included, except the log and settings."""
    return sorted(p.name for p in folder.iterdir() if p.is_file() and p.name not in ("etl_run.log", "pipeline.yaml"))


# --- the known sample -------------------------------------------------------

def test_sample_generator_matches_the_files_in_the_repo(sample_data):
    for name in ("january_sales.csv", "february_sales.csv"):
        made = (sample_data / "raw_corporate_reports" / name).read_bytes()
        assert made == (REPO / "raw_corporate_reports" / name).read_bytes()


def test_sample_counts(sample_data, run_script):
    done = run_script()
    assert done.returncode == 0, done.stderr
    clean = read(sample_data / "production_cleaned_sales_data.csv")
    rejected = read(sample_data / "rejected.csv")
    assert (len(clean), len(rejected)) == (69, 17)
    assert "Rows read:                 100" in done.stdout
    assert "Duplicate rows removed:    14" in done.stdout


def test_sample_total(sample_data, run_script):
    run_script()
    clean = read(sample_data / "production_cleaned_sales_data.csv")
    total = sum(int(r["Quantity Ordered"]) * float(r["Unit Price"]) for r in clean)
    assert round(total, 2) == 16497.95


def test_total_matches_the_raw_files_added_up_separately(sample_data, run_script):
    """Work the total out from the raw files with none of the pipeline's code."""
    seen, by_hand = set(), Decimal(0)
    for path in (sample_data / "raw_corporate_reports").iterdir():
        with open(path, newline="", encoding="utf-8") as handle:
            for cells in list(csv.reader(handle))[1:]:
                row = tuple(cell.strip() for cell in cells)
                if row in seen:
                    continue
                seen.add(row)
                try:
                    by_hand += Decimal(row[3]) * Decimal(row[4])
                except InvalidOperation:
                    pass
    run_script()
    clean = read(sample_data / "production_cleaned_sales_data.csv")
    assert sum(Decimal(r["Quantity Ordered"]) * Decimal(r["Unit Price"]) for r in clean) == by_hand
    assert by_hand == Decimal("16497.95")


def test_every_output_row_points_to_its_exact_input_row(sample_data, run_script):
    run_script()
    source = {}
    for path in (sample_data / "raw_corporate_reports").iterdir():
        with open(path, newline="", encoding="utf-8") as handle:
            for number, cells in enumerate(csv.reader(handle), start=1):
                source[path.name, str(number)] = cells
    for row in read(sample_data / "rejected.csv"):
        original = source[row["source_file"], row["source_row"]]
        assert [row[name] for name in SALES.column_names] == original
    for row in read(sample_data / "production_cleaned_sales_data.csv"):
        original = [cell.strip() for cell in source[row["source_file"], row["source_row"]]]
        assert [row[name] for name in SALES.column_names] == original


def test_good_row_survives_when_its_other_copy_is_bad(sample_data, run_script):
    run_script()
    clean = {r["Transaction ID"]: r for r in read(sample_data / "production_cleaned_sales_data.csv")}
    noted = [r for r in read(sample_data / "rejected.csv") if "valid copy kept" in r["reason"]]
    assert sorted(r["Transaction ID"] for r in noted) == ["10769", "15311", "63707", "72955", "74820", "77221"]
    for row in noted:
        kept = clean[row["Transaction ID"]]
        assert f"valid copy kept: {kept['source_file']} row {kept['source_row']}" in row["reason"]


# --- headers and schema -----------------------------------------------------

def test_header_case_spaces_and_order_do_not_matter(tmp_path, write_input, run_script):
    write_input("a.csv", HEADER + "1,Hub,Tech,2,10.5\n")
    write_input("b.csv", "\ufeffunit  price,TRANSACTION ID,Category,Product\u00a0Name , quantity ordered\n20.0,2,Tech,Mat,3\n")
    assert run_script().returncode == 0
    second = read(tmp_path / "production_cleaned_sales_data.csv")[1]
    assert [second[n] for n in SALES.column_names] == ["2", "Mat", "Tech", "3", "20.0"]


def test_different_columns_stop_the_run(tmp_path, write_input, run_script):
    write_input("good.csv", HEADER + "1,Hub,Tech,2,10.5\n")
    write_input("renamed.csv", HEADER.replace("Quantity Ordered", "Qty") + "2,Mat,Tech,5,10.0\n")
    write_input("doubled.csv", HEADER.replace("Category", "unit price ") + "3,Mat,1,5,10.0\n")
    done = run_script()
    assert done.returncode == 1
    assert "renamed.csv: missing column 'Quantity Ordered', unexpected column 'Qty'" in done.stderr
    assert "doubled.csv: missing column 'Category', column 'Unit Price' appears more than once" in done.stderr
    assert "good.csv" not in done.stderr
    assert outputs(tmp_path) == []


@pytest.mark.parametrize("name, text, message", [
    ("empty.csv", "", "empty.csv: the first row is empty"),
    ("ragged.csv", HEADER + "1,Hub,Tech,2,10.5\n2,Hub, black,Tech,2,10.5\n", "ragged.csv: row 3 has 6 values but the header has 5"),
])
def test_unreadable_file_is_named_and_nothing_is_written(tmp_path, write_input, run_script, name, text, message):
    write_input("good.csv", HEADER + "1,Hub,Tech,2,10.5\n")
    write_input(name, text)
    done = run_script()
    assert done.returncode == 1
    assert message in done.stderr
    assert "Traceback" not in done.stderr
    assert outputs(tmp_path) == []


def test_no_supported_files_is_a_failure(tmp_path, write_input, run_script):
    write_input("report.pdf", "x")
    done = run_script()
    assert done.returncode == 1
    assert "No files to read" in done.stderr and "report.pdf" in done.stderr


def test_unread_file_is_reported(write_input, run_script):
    write_input("a.csv", HEADER + "1,Hub,Tech,2,10.5\n")
    write_input("report.pdf", "x")
    assert "NOT READ: report.pdf" in run_script().stderr


# --- values are never changed silently --------------------------------------

def test_ids_keep_their_exact_text(tmp_path, write_input, run_script):
    write_input("a.csv", HEADER + "00123,Hub,Tech,2,10.5\nNA,Hub,Tech,2,10.5\n")
    run_script()
    clean = read(tmp_path / "production_cleaned_sales_data.csv")
    assert [r["Transaction ID"] for r in clean] == ["00123", "NA"]


@pytest.mark.parametrize("quantity, price, reason", [
    ("2.7", "10", "Quantity Ordered is not a whole number: '2.7'"),
    ("inf", "10", "Quantity Ordered is not a plain number: 'inf'"),
    ("nan", "10", "Quantity Ordered is not a plain number: 'nan'"),
    ("1e3", "10", "Quantity Ordered is not a plain number: '1e3'"),
    ("2", "$15.00", "Unit Price is not a plain number: '$15.00'"),
    ("2", '"1,200.50"', "Unit Price is not a plain number: '1,200.50'"),
    ("2", "1234567890123456", "Unit Price has too many digits to store exactly: '1234567890123456'"),
    ("  ", "", "Quantity Ordered is blank; Unit Price is blank"),
])
def test_unusable_number_is_rejected_with_a_reason(tmp_path, write_input, run_script, quantity, price, reason):
    write_input("a.csv", HEADER + f"1,Hub,Tech,{quantity},{price}\n")
    assert run_script().returncode == 0
    assert read(tmp_path / "production_cleaned_sales_data.csv") == []
    assert [r["reason"] for r in read(tmp_path / "rejected.csv")] == [reason]


def test_real_zero_and_negative_numbers_are_kept(tmp_path, write_input, run_script):
    write_input("a.csv", HEADER + "1,Hub,Tech,0,0\n2,Hub,Tech,-3,10.5\n3,Hub,Tech,4.0,.5\n")
    run_script()
    clean = read(tmp_path / "production_cleaned_sales_data.csv")
    assert [(r["Quantity Ordered"], r["Unit Price"]) for r in clean] == [("0", "0"), ("-3", "10.5"), ("4", ".5")]


# --- notes on rejected rows --------------------------------------------------

def test_no_valid_copy_note_when_the_other_row_disagrees(tmp_path, write_input, run_script):
    write_input("a.csv", HEADER + "1,Hub,Tech,,10\n1,Mat,Tech,3,10\n")
    run_script()
    assert read(tmp_path / "rejected.csv")[0]["reason"] == "Quantity Ordered is blank"


# --- source rows ------------------------------------------------------------

def test_source_row_counts_blank_lines_and_multiline_cells_like_a_spreadsheet(tmp_path, write_input, run_script):
    write_input("a.csv", HEADER + '1,"Hub\nblack",Tech,2,10\n\n2,Mat,Tech,1,5\n')
    run_script()
    clean = read(tmp_path / "production_cleaned_sales_data.csv")
    assert [(r["Transaction ID"], r["source_row"]) for r in clean] == [("1", "2"), ("2", "4")]


def test_file_with_headers_but_no_rows_does_not_disturb_row_numbers(tmp_path, write_input, run_script):
    write_input("a.csv", HEADER + "1,Hub,Tech,2,10\n")
    write_input("b.csv", HEADER)
    done = run_script()
    assert done.returncode == 0 and "Read b.csv: 0 rows" in done.stdout
    assert read(tmp_path / "production_cleaned_sales_data.csv")[0]["source_row"] == "2"


# --- settings ---------------------------------------------------------------

def test_another_dataset_needs_only_new_settings(tmp_path, write_input):
    """Optional blanks are kept, and an ID column is not needed."""
    write_input("a.csv", "Invoice,Customer ID,Quantity,Price\nC1,,-2,1.5\nA2,17850,,2.5\nA2,17850,x,2.5\n")
    settings = Settings(input_folder=SALES.input_folder, columns=(
        Column("Invoice", TEXT, required=True), Column("Customer ID"),
        Column("Quantity", WHOLE), Column("Price", DECIMAL, required=True),
    ))
    result = clean_folder(settings, tmp_path)
    assert list(result.clean["Invoice"]) == ["C1", "A2"]
    assert result.clean["Quantity"].isna().tolist() == [False, True]
    assert list(result.rejected["reason"]) == ["Quantity is not a plain number: 'x'"]


def test_wrong_settings_are_caught():
    with pytest.raises(ValueError, match="is not one of the columns"):
        replace(SALES, id_column="Order No")
    with pytest.raises(ValueError, match="must be a required column"):
        replace(SALES, id_column="Category")
    with pytest.raises(ValueError, match="same name"):
        replace(SALES, rejected_file=SALES.clean_file)
    with pytest.raises(ValueError, match="must end in .csv or .xlsx"):
        replace(SALES, clean_file="clean.pdf")
