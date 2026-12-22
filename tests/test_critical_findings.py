"""One test per critical finding in the audit.

These tests only run the script and read its output file, so the same tests also run
on the version before Phase 1, where all three must fail:

    git show 9d706d4:etl_data_cleaner.py > /tmp/old_etl_data_cleaner.py
    python -m pytest tests/test_critical_findings.py --script /tmp/old_etl_data_cleaner.py
"""
import csv

DATA_COLUMNS = ["Transaction ID", "Product Name", "Category", "Quantity Ordered", "Unit Price"]


def read_output(folder):
    with open(folder / "production_cleaned_sales_data.csv", newline="", encoding="utf-8") as handle:
        header, *rows = list(csv.reader(handle))
    return header, rows


def test_duplicates_are_removed(sample_data, run_script):
    assert run_script().returncode == 0
    header, rows = read_output(sample_data)
    positions = [header.index(name) for name in DATA_COLUMNS]
    records = [tuple(row[i] for i in positions) for row in rows]
    assert len(records) - len(set(records)) == 0, "duplicate rows are still in the output"


def test_bad_numbers_do_not_become_zero(sample_data, run_script):
    """No quantity or price in the sample input is 0, so any 0 in the output was invented."""
    assert run_script().returncode == 0
    header, rows = read_output(sample_data)
    quantity, price = header.index("Quantity Ordered"), header.index("Unit Price")
    invented = [row for row in rows if float(row[quantity]) == 0 or float(row[price]) == 0]
    assert len(invented) == 0, "blank or unreadable numbers were turned into 0"


def test_header_spacing_does_not_split_a_column(tmp_path, write_input, run_script):
    write_input("a.csv", "Transaction ID ,Product Name,Category,Quantity Ordered,Unit Price\n1001,Hub,Tech,2,10.5\n")
    write_input("b.csv", "Transaction ID,Product Name,Category,Quantity Ordered,Unit Price\n1002,Mat,Tech,1,20.0\n")
    assert run_script().returncode == 0
    header, rows = read_output(tmp_path)
    assert header.count("Transaction ID") == 1, "the ID column was split in two"
    assert sorted(row[header.index("Transaction ID")] for row in rows) == ["1001", "1002"]
