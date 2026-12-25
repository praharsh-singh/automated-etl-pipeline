"""The change log must account for every difference between the input and the clean file."""
import csv
import random
from dataclasses import replace

import pytest

from etl_cleaner.changes import describe_trim
from etl_cleaner.pipeline import run
from etl_cleaner.settings import DECIMAL, TEXT, WHOLE, Column, Settings
from samples import SALES

LINES = Settings(columns=tuple(
    Column(c.name, c.type, required=c.required) for c in SALES.columns), id_column=None, separate_files=True)

RULES = replace(LINES, columns=(
    Column("Transaction ID", required=True), Column("Product Name", letter_case="upper"),
    Column("Category", same_as=(("Tech", ("T", "Technology")),)),
    Column("Quantity Ordered", WHOLE, required=True, min=1.0),
    Column("Unit Price", DECIMAL, required=True, currency=("$",), max=10.0),
))


def read(path):
    with open(path, newline="", encoding="utf-8") as handle:
        return list(csv.reader(handle))


def replay(folder, settings=SALES):
    """Rebuild the clean file using only the input files, changes.csv and rejected.csv."""
    cells = {}
    for path in (folder / settings.input_folder).glob("*.csv"):
        for number, row in enumerate(read(path), start=1):
            if any(cell.strip() for cell in row):
                cells[path.name, number] = row
    header_of = {file: list(row) for (file, number), row in cells.items() if number == 1}

    changes = read(folder / settings.changes_file)[1:]
    for file, number, column, old, new, rule, _ in changes:
        if rule == "heading cleaned":
            header_of[file][header_of[file].index(old)] = new
    for file, number, column, old, new, rule, _ in changes:
        key = (file, int(number))
        if rule == "duplicate row removed":
            del cells[key]
        elif rule != "heading cleaned":
            position = header_of[file].index(column)
            assert cells[key][position] == old, "the log does not quote the real old value"
            cells[key][position] = new
    for row in read(folder / settings.rejected_file)[1:]:
        del cells[row[-3], int(row[-2])]

    return [
        [row[header_of[file].index(name)] for name in settings.column_names] + [file, str(number)]
        for (file, number), row in sorted(cells.items()) if number != 1
    ]


def test_replaying_the_log_on_the_sample_gives_the_clean_file(sample_data, run_script):
    assert run_script().returncode == 0
    assert replay(sample_data) == read(sample_data / SALES.clean_file)[1:]


def test_sample_change_counts(sample_data, run_script):
    run_script()
    rules = [row[5] for row in read(sample_data / "changes.csv")[1:]]
    assert {rule: rules.count(rule) for rule in set(rules)} == {
        "heading cleaned": 4, "spaces trimmed": 11, "duplicate row removed": 14}


@pytest.mark.parametrize("settings", [SALES, LINES, RULES], ids=["with ID", "without ID", "with rules"])
def test_replaying_the_log_on_random_messy_files(tmp_path, settings, capsys):
    pick = random.Random(7)
    for attempt in range(25):
        folder = tmp_path / str(attempt)
        (folder / settings.input_folder).mkdir(parents=True)
        for name in ("a.csv", "b.csv", "c.csv")[:pick.randint(1, 3)]:
            order = pick.sample(settings.column_names, len(settings.column_names))
            choices = {
                "Transaction ID": ["1", "01", "2", "", " 3", "4", "5"], "Product Name": ["Hub", " Hub", "M\nat", 'a"b, c'],
                "Category": ["T", "", "\u00a0T"], "Quantity Ordered": ["1", "2.0", " 2", "+3", "2.7", "", "-1", "x"],
                "Unit Price": ["10", "10.0", " 10.50 ", ".5", "$5", ""],
            }
            with open(folder / settings.input_folder / name, "w", newline="", encoding="utf-8") as handle:
                writer = csv.writer(handle)
                writer.writerow([pick.choice([c, f" {c}", c.upper()]) for c in order])
                writer.writerows([pick.choice(choices[c]) for c in order] for _ in range(pick.randint(0, 30)))
        assert run(settings, folder) == 0
        assert replay(folder, settings) == read(folder / settings.clean_file)[1:]


def test_number_changes_are_logged_and_decimals_keep_their_text(tmp_path, write_input, run_script):
    write_input("a.csv", "Transaction ID,Product Name,Category,Quantity Ordered,Unit Price\n1,Hub,Tech, 2.0,10.50\n")
    run_script()
    assert read(tmp_path / SALES.clean_file)[1] == ["1", "Hub", "Tech", "2", "10.50", "a.csv", "2"]
    assert read(tmp_path / "changes.csv")[1:] == [
        ["a.csv", "2", "Quantity Ordered", " 2.0", "2", "spaces trimmed, number format",
         "removed 1 space at start"]]


def test_removed_row_names_the_kept_row_it_matches(tmp_path, write_input, run_script):
    header = "Transaction ID,Product Name,Category,Quantity Ordered,Unit Price\n"
    write_input("a.csv", header + "1,Hub,Tech,2,10\n2,Mat,Tech,1,5\n")
    write_input("b.csv", header + "2,Mat ,Tech,1.0,5.00\n")
    run_script()
    assert read(tmp_path / "changes.csv")[1:] == [
        ["b.csv", "2", "", "", "", "duplicate row removed", "same as a.csv row 3"]]


@pytest.mark.parametrize("old, new, words", [
    ("Hub ", "Hub", "removed 1 space at end"),
    ("  Hub", "Hub", "removed 2 spaces at start"),
    (" Hub  ", "Hub", "removed 1 space at start, 2 spaces at end"),
    ("\tHub", "Hub", "removed 1 blank character at start"),
    ("   ", "", "removed 3 spaces"),
    ("Hub", "Hub", ""),
])
def test_invisible_changes_are_described_in_words(old, new, words):
    assert describe_trim(old, new) == words
