"""Shared helpers. Every end-to-end test runs in its own temporary folder."""
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent


def pytest_addoption(parser):
    parser.addoption(
        "--script",
        default=str(REPO / "etl_data_cleaner.py"),
        help="cleaning script to test; point it at an older version to see the critical tests fail",
    )


@pytest.fixture
def run_script(request, tmp_path):
    """Return a function that runs the cleaning script in tmp_path, as a user would."""
    script = Path(request.config.getoption("--script")).resolve()

    def run():
        shutil.copy(REPO / "pipeline.yaml", tmp_path)
        return subprocess.run([sys.executable, str(script)], cwd=tmp_path, capture_output=True, text=True)

    return run


@pytest.fixture
def write_input(tmp_path):
    folder = tmp_path / "raw_corporate_reports"
    folder.mkdir(exist_ok=True)

    def write(name, text):
        (folder / name).write_bytes(text.encode("utf-8"))

    return write


@pytest.fixture
def sample_data(tmp_path):
    """The seeded messy sample: 100 rows whose errors are known in advance."""
    subprocess.run([sys.executable, str(REPO / "get_data.py")], cwd=tmp_path, check=True, capture_output=True)
    return tmp_path
