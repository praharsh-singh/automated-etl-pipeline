"""Run the cleaning pipeline: python etl_data_cleaner.py

Reads the CSV, TSV, TXT, Excel and JSON files in raw_corporate_reports/ under the current folder.
Columns, types and file names are set in etl_cleaner/settings.py.
"""
import sys

from etl_cleaner.pipeline import run
from etl_cleaner.settings import SALES

if __name__ == "__main__":
    sys.exit(run(SALES))
