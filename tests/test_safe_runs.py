"""A run either finishes completely or leaves the previous results alone."""
import os
from dataclasses import replace

import pytest

from etl_cleaner import extract, load, pipeline
from etl_cleaner.pipeline import run
from etl_cleaner.settings import SALES

HEADER = "Transaction ID,Product Name,Category,Quantity Ordered,Unit Price\n"
OUTPUTS = [SALES.clean_file, SALES.rejected_file, SALES.changes_file, SALES.review_file, SALES.workbook_file]


def snapshot(folder):
    """Contents of every file next to the input folder, hidden ones included, except the log."""
    return {p.name: p.read_bytes() for p in folder.iterdir() if p.is_file() and p.name != SALES.log_file}


@pytest.fixture
def finished_run(tmp_path, write_input):
    """A folder with results from one good run, and new input waiting."""
    write_input("a.csv", HEADER + "1,Hub,Tech,2,10\n")
    assert run(SALES, tmp_path) == 0
    before = snapshot(tmp_path)
    assert sorted(before) == sorted(OUTPUTS)
    write_input("a.csv", HEADER + "9,New,Tech,9,99\n9,New ,Tech,9,99\n8,New,Tech,,1\n")
    return tmp_path, before


def test_bad_input_leaves_previous_results_untouched(finished_run, write_input, capsys):
    folder, before = finished_run
    write_input("b.csv", "Wrong,Columns\n1,2\n")
    assert run(SALES, folder) == 1
    assert snapshot(folder) == before
    assert "from an earlier run" in capsys.readouterr().err


@pytest.mark.parametrize("fail_at", range(1, 11))
def test_failure_at_any_file_swap_restores_everything(finished_run, monkeypatch, capsys, fail_at):
    """Five files, two moves each: fail at every one of the ten in turn."""
    folder, before = finished_run
    real, calls = os.replace, []

    def replace_or_fail(source, target):
        calls.append(target)
        if len(calls) == fail_at:
            raise PermissionError(13, "Permission denied")
        real(source, target)

    monkeypatch.setattr(load.os, "replace", replace_or_fail)
    assert run(SALES, folder) == 1
    assert snapshot(folder) == before
    assert "cannot be written (Permission denied)" in capsys.readouterr().err


@pytest.mark.parametrize("fail_at", range(1, 6))
def test_failure_on_a_first_run_leaves_no_files(tmp_path, write_input, monkeypatch, fail_at):
    write_input("a.csv", HEADER + "1,Hub,Tech,2,10\n")
    real, calls = os.replace, []

    def replace_or_fail(source, target):
        calls.append(target)
        if len(calls) == fail_at:
            raise PermissionError(13, "Permission denied")
        real(source, target)

    monkeypatch.setattr(load.os, "replace", replace_or_fail)
    assert run(SALES, tmp_path) == 1
    assert snapshot(tmp_path) == {}


def test_failure_while_writing_leaves_previous_results(finished_run, monkeypatch, capsys):
    folder, before = finished_run
    real = load.pd.DataFrame.to_csv

    def full_disk(table, path, **options):
        if SALES.changes_file in str(path):
            path.write_text("half a fi")
            raise OSError(28, "No space left on device")
        return real(table, path, **options)

    monkeypatch.setattr(load.pd.DataFrame, "to_csv", full_disk)
    assert run(SALES, folder) == 1
    assert snapshot(folder) == before
    assert "changes.csv: cannot be written (No space left on device)" in capsys.readouterr().err


def test_interrupting_with_ctrl_c_restores_previous_results(finished_run, monkeypatch):
    folder, before = finished_run
    real, calls = os.replace, []

    def interrupted(source, target):
        calls.append(target)
        if len(calls) == 4:
            raise KeyboardInterrupt
        real(source, target)

    monkeypatch.setattr(load.os, "replace", interrupted)
    with pytest.raises(KeyboardInterrupt):
        run(SALES, folder)
    assert snapshot(folder) == before


def test_input_deleted_during_the_run_is_named(finished_run, monkeypatch, capsys):
    folder, before = finished_run
    real = extract.find_files

    def find_then_lose_one(source):
        files, others = real(source)
        files[0].unlink()
        return files, others

    monkeypatch.setattr(extract, "find_files", find_then_lose_one)
    assert run(SALES, folder) == 1
    assert "a.csv: cannot be read (FileNotFoundError" in capsys.readouterr().err
    assert snapshot(folder) == before


@pytest.mark.skipif(not hasattr(os, "geteuid") or os.geteuid() == 0, reason="needs a normal user on macOS or Linux")
@pytest.mark.parametrize("name", ["a.csv", "b.xlsx", "c.xls", "d.json"])
def test_input_without_read_permission_is_named(finished_run, capsys, name):
    folder, before = finished_run
    locked = folder / SALES.input_folder / name
    locked.write_text("x")
    locked.chmod(0)
    try:
        assert run(SALES, folder) == 1
    finally:
        locked.chmod(0o600)
    assert f"{name}: cannot be read (PermissionError" in capsys.readouterr().err
    assert snapshot(folder) == before


@pytest.mark.skipif(not hasattr(os, "geteuid") or os.geteuid() == 0, reason="needs a normal user on macOS or Linux")
def test_folder_that_cannot_be_written_to_keeps_previous_results(finished_run, capsys):
    folder, before = finished_run
    folder.chmod(0o500)
    try:
        assert run(SALES, folder) == 1
    finally:
        folder.chmod(0o700)
    assert "cannot be written (Permission denied)" in capsys.readouterr().err
    assert snapshot(folder) == before


def test_unexpected_error_is_short_on_screen_and_detailed_in_the_log(finished_run, monkeypatch, capsys):
    folder, before = finished_run
    monkeypatch.setattr(pipeline, "split_rows", lambda *args: 1 / 0)
    assert run(SALES, folder) == 1
    shown = capsys.readouterr().err
    assert "STOPPED: unexpected ZeroDivisionError" in shown and "Traceback" not in shown
    assert "Traceback" in (folder / SALES.log_file).read_text()
    assert snapshot(folder) == before


def test_skipping_bad_files_is_opt_in_and_never_silent(tmp_path, write_input, capsys):
    write_input("good.csv", HEADER + "1,Hub,Tech,2,10\n")
    write_input("broken.csv", "")
    assert run(SALES, tmp_path) == 1
    assert run(replace(SALES, skip_bad_files=True), tmp_path) == 2
    assert "SKIPPED broken.csv: the first row is empty" in capsys.readouterr().err
    assert (tmp_path / SALES.clean_file).exists()


def test_skipping_stops_when_no_file_is_usable(tmp_path, write_input):
    write_input("broken.csv", "")
    assert run(replace(SALES, skip_bad_files=True), tmp_path) == 1
    assert snapshot(tmp_path) == {}


def test_log_keeps_every_run_with_its_exit_code(tmp_path, write_input):
    write_input("a.csv", HEADER + "1,Hub,Tech,2,10\n")
    run(SALES, tmp_path)
    run(SALES, tmp_path)
    text = (tmp_path / SALES.log_file).read_text()
    assert text.count("Run started") == text.count("Run finished with exit code 0") == 2
    assert text.count("Clean rows:") == 2


def test_log_that_cannot_be_written_stops_the_run(tmp_path, write_input, capsys):
    write_input("a.csv", HEADER + "1,Hub,Tech,2,10\n")
    (tmp_path / SALES.log_file).mkdir()
    assert run(SALES, tmp_path) == 1
    assert "etl_run.log cannot be written" in capsys.readouterr().err
    assert snapshot(tmp_path) == {}
