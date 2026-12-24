"""The sample job, read from the settings file that a user would run."""
from pathlib import Path

from etl_cleaner.config import load_settings

SALES = load_settings(Path(__file__).resolve().parent.parent / "pipeline.yaml")
