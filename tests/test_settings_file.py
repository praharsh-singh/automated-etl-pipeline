"""The settings file: what it can say, and what a mistake in it looks like."""
import csv
import shutil
from pathlib import Path

import openpyxl
import pytest

from etl_cleaner.cli import main
from etl_cleaner.config import load_settings
from etl_cleaner.errors import PipelineError
from etl_cleaner.settings import DECIMAL, TEXT, WHOLE, Column, Settings

REPO = Path(__file__).resolve().parent.parent
GOOD = """\
input_folder: in
columns:
  Order ID: {type: text, required: yes, also_called: [Order No, "Ref #"]}
  Quantity: {type: whole number, required: yes, also_called: Qty}
  Price: decimal number
  Notes:
"""


@pytest.fixture
def job(tmp_path):
    """Write a settings file and input files; return the path of the settings file."""
    (tmp_path / "in").mkdir()

    def write(settings=GOOD, **files):
        for name, text in files.items():
            (tmp_path / "in" / f"{name}.csv").write_text(text, encoding="utf-8")
        path = tmp_path / "job.yaml"
        path.write_text(settings, encoding="utf-8")
        return path

    return write


def problems(path):
    with pytest.raises(PipelineError) as error:
        load_settings(path)
    return str(error.value)


def snapshot(folder):
    return sorted(str(p.relative_to(folder)) for p in folder.rglob("*"))


# --- reading the file ---------------------------------------------------------

def test_short_and_long_forms(job):
    assert load_settings(job()) == Settings(input_folder="in", columns=(
        Column("Order ID", TEXT, True, ("Order No", "Ref #")), Column("Quantity", WHOLE, True, ("Qty",)),
        Column("Price", DECIMAL), Column("Notes", TEXT)))


def test_every_option(job):
    settings = load_settings(job(GOOD + """\
workbook: out/clean.xlsx
log: logs/run.txt
row_id: Order ID
row_id_conflicts: review
repeats_in_one_file: remove
skip_bad_files: Yes
separate_files: true
file_names: {clean: orders.xlsx, review: other/review.csv}
"""))
    assert (settings.workbook_file, settings.log_file, settings.id_column) == ("out/clean.xlsx", "logs/run.txt", "Order ID")
    assert not settings.reject_id_conflicts and settings.remove_repeats_within_file
    assert settings.skip_bad_files and settings.separate_files
    # Files without a folder of their own go next to the workbook.
    assert [settings.clean_file, settings.rejected_file, settings.review_file] == [
        "out/orders.xlsx", "out/rejected.csv", "other/review.csv"]


def test_names_that_yaml_would_normally_change(job):
    """Plain YAML reads No as false, 2024 as a number and 1_000 as 1000."""
    path = job("input_folder: in\ncolumns:\n  No: text\n  2024: whole number\n  1_000: text\n  2024-01-05: text\n  ~: text\n")
    assert load_settings(path).column_names == ["No", "2024", "1_000", "2024-01-05", "~"]


@pytest.mark.parametrize("change, message", [
    (("type: text,", "typ: text,"), "line 3: unknown setting 'typ' in column 'Order ID'. Did you mean 'type'?"),
    (("Price: decimal number", "Price: decimal"), "line 5: the type of column 'Price' must be one of: text, whole number, decimal number, date; not 'decimal'. Did you mean 'decimal number'?"),
    (("required: yes, also_called: Qty", "required: maybe"), "line 4: 'required' of column 'Quantity' must be yes or no, not 'maybe'"),
    (("input_folder: in", "input_foldr: in"), "line 1: unknown setting 'input_foldr' in the settings. Did you mean 'input_folder'?"),
    (("input_folder: in", "input_foldr: in"), "'input_folder' is missing"),
    (("input_folder: in", "input_folder:"), "line 1: 'input_folder' is empty"),
    (("  Notes:", "  Price: text"), "line 6: 'Price' appears twice in columns"),
    (("Price: decimal number", "Price: “text”"), "line 5: the type of column 'Price' has curly quotes"),
    (("  Notes:", "  Notes: [text]"), "line 6: column 'Notes' must be a list of 'name: value' lines"),
    (("  Notes:", "\tNotes:"), "job.yaml line 6: cannot be understood; use spaces, not tabs"),
    (("Notes:", 'Notes: {type: text'), "cannot be understood; check for a missing colon, bracket or quote"),
])
def test_mistakes_are_explained_with_their_line(job, change, message):
    assert GOOD.count(change[0]) == 1
    assert message in problems(job(GOOD.replace(*change)))


def test_all_mistakes_are_reported_at_once(job):
    text = problems(job("input_folder: in\nworkbok: x.xlsx\ncolumns:\n  A: number\n  B: {need: yes}\n"))
    assert [line for line in ("line 2", "line 4", "line 5") if line in text] == ["line 2", "line 4", "line 5"]


@pytest.mark.parametrize("extra, message", [
    ("row_id: Order\n", "the row ID 'Order' is not one of the columns"),
    ("row_id: Price\n", "the row ID 'Price' must be a required column"),
    ("workbook: clean.csv\n", "'clean.csv' must end in .xlsx"),
    ("workbook: in/clean.xlsx\n", "would be written into the input folder"),
    ("workbook: ./in/clean.xlsx\n", "would be written into the input folder"),
    ("file_names: {review: changes.csv}\n", "two output files have the same name"),
])
def test_settings_that_do_not_fit_together(job, extra, message):
    assert message in problems(job(GOOD + extra))


def test_one_heading_cannot_mean_two_columns(job):
    path = job(GOOD.replace("  Notes:", "  Notes: {also_called: [QTY]}"))
    assert "the heading 'QTY' is used for two columns" in problems(path)


@pytest.mark.parametrize("name", ["source_file", "source_row", "reason"])
def test_names_the_tool_uses_itself_are_refused(job, tmp_path, name):
    """They would be overwritten. The heading can still be read, under another name."""
    assert f"the tool adds its own column '{name}'" in problems(job(GOOD.replace("Notes:", f"{name}: text")))
    path = job(GOOD.replace("Notes:", "Client notes: {also_called: [%s]}" % name),
               a=f"Order ID,Quantity,Price,{name}\n1,2,3,keep me\n")
    assert main(["run", str(path)]) == 0
    sheet = openpyxl.load_workbook(tmp_path / "cleaned_data.xlsx")["Clean data"]
    assert sheet["D2"].value == "keep me"


@pytest.mark.parametrize("content, message", [
    (b"", "is empty"), (b"# only a comment\n", "is empty"), (b"\xff\xfe\x00", "is not a plain text file"),
    (b"just some words", "must be a list of 'name: value' lines")])
def test_files_that_are_not_settings(tmp_path, content, message):
    path = tmp_path / "job.yaml"
    path.write_bytes(content)
    assert message in problems(path)


# --- other names for a column ---------------------------------------------------

def test_files_with_different_headings_are_merged(job, tmp_path):
    path = job(GOOD + "separate_files: yes\n",
               a="Order ID,Quantity,Price,Notes\n1,2,3,x\n", b="notes,PRICE, qty ,Ref  #\ny,6,5,4\n")
    assert main(["run", str(path)]) == 0
    with open(tmp_path / "clean_data.csv", newline="", encoding="utf-8") as handle:
        assert [row[:4] for row in csv.reader(handle)] == [
            ["Order ID", "Quantity", "Price", "Notes"], ["1", "2", "3", "x"], ["4", "5", "6", "y"]]
    with open(tmp_path / "changes.csv", newline="", encoding="utf-8") as handle:
        changes = {row[3]: (row[4], row[5], row[6]) for row in csv.reader(handle)}
    assert changes["Ref  #"] == ("Order ID", "heading renamed", "the settings list 'Ref  #' as another name for 'Order ID'")
    assert changes["PRICE"][1] == "heading cleaned"


def test_two_headings_for_one_column_stop_the_run(job, capsys):
    path = job(a="Order ID,Quantity,Qty,Price,Notes\n1,2,3,4,x\n")
    assert main(["run", str(path)]) == 1
    assert "a.csv: column 'Quantity' appears more than once: Quantity, Qty" in capsys.readouterr().err


def test_unknown_heading_suggests_also_called(job, capsys):
    path = job(a="Order ID,Amount,Price,Notes\n1,2,3,x\n")
    assert main(["run", str(path)]) == 1
    shown = capsys.readouterr().err
    assert "missing column 'Quantity', unexpected column 'Amount'" in shown and "'also_called'" in shown


# --- commands ---------------------------------------------------------------------

def test_check_writes_nothing(job, tmp_path, capsys):
    path = job(GOOD + "workbook: new/clean.xlsx\n", a="Order ID,Quantity,Price,Notes\n1,2,3,x\n")
    before = snapshot(tmp_path)
    assert main(["check", str(path)]) == 0
    shown = capsys.readouterr().out
    assert "Quantity: whole number, required, also called Qty" in shown
    assert "a.csv: 1 rows, columns match" in shown and "Nothing was written" in shown
    assert snapshot(tmp_path) == before


def test_check_finds_problems_in_the_files(job, capsys):
    assert main(["check", str(job(a="Wrong\n1\n"))]) == 1
    assert "missing column 'Order ID'" in capsys.readouterr().err


def test_paths_are_relative_to_the_settings_file(job, tmp_path, monkeypatch):
    path = job(GOOD + "workbook: results/2024/clean.xlsx\n", a="Order ID,Quantity,Price,Notes\n1,2,3,x\n")
    (tmp_path / "elsewhere").mkdir()
    monkeypatch.chdir(tmp_path / "elsewhere")
    assert main([str(path)]) == 0  # the word "run" can be left out
    assert sorted(p.name for p in (tmp_path / "results" / "2024").iterdir()) == ["clean.xlsx", "etl_run.log"]
    assert list((tmp_path / "elsewhere").iterdir()) == []


def test_missing_settings_file(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    assert main([]) == 1
    assert "Settings file not found: pipeline.yaml" in capsys.readouterr().err
    assert list(tmp_path.iterdir()) == []


def test_wrong_command_does_not_use_exit_code_2(capsys):
    with pytest.raises(SystemExit) as stopped:
        main(["clean", "job.yaml"])
    assert stopped.value.code == 1
    assert "unknown command 'clean'; use run or check" in capsys.readouterr().err


# --- two different datasets, one code base ------------------------------------------

def test_the_shop_example_needs_only_its_settings_file(tmp_path):
    shutil.copytree(REPO / "examples" / "shop_orders", tmp_path / "shop", ignore=shutil.ignore_patterns("results"))
    assert main(["run", str(tmp_path / "shop" / "pipeline.yaml")]) == 0
    book = openpyxl.load_workbook(tmp_path / "shop" / "results" / "clean_orders.xlsx")
    assert {name: book[name].max_row - 1 for name in book.sheetnames[1:]} == {
        "Clean data": 10, "Rejected": 2, "Review": 2, "Changes": 13, "Row sources": 10}
    assert sorted(row[0].value for row in book["Clean data"].iter_rows(min_row=2)).count("1001") == 2
