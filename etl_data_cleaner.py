"""Merge and clean spreadsheets.

    python etl_data_cleaner.py                   run the job in pipeline.yaml
    python etl_data_cleaner.py run shop.yaml     run another job
    python etl_data_cleaner.py check shop.yaml   check a job without writing anything
"""
import sys

from etl_cleaner.cli import main

if __name__ == "__main__":
    sys.exit(main())
