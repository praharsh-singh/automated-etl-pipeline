"""Load: write all results, or none of them."""
import os
from pathlib import Path

import pandas as pd

from .errors import PipelineError


def write_all(tables: dict[Path, pd.DataFrame]) -> None:
    """Write each table to its path as CSV.

    Every file is first written in full under a temporary name. Only then are the real
    files swapped in. If any step fails, the files from the previous run are put back.
    """
    mark = f".{os.getpid()}"
    staged = {path: path.with_name(f".{path.name}{mark}.new") for path in tables}
    backups = {path: path.with_name(f".{path.name}{mark}.old") for path in tables}
    current = None
    try:
        for current, table in tables.items():
            table.to_csv(staged[current], index=False, encoding="utf-8")
        try:
            for current in tables:
                if current.exists():
                    os.replace(current, backups[current])
                os.replace(staged[current], current)
        except BaseException:
            for path in tables:
                if backups[path].exists():
                    os.replace(backups[path], path)
                elif not staged[path].exists():
                    path.unlink(missing_ok=True)
            raise
        # Reached only when every new file is in place, so a backup is never lost early.
        for path in backups.values():
            path.unlink(missing_ok=True)
    except OSError as error:
        raise PipelineError(f"{current.name}: cannot be written ({error.strerror or error})") from error
    finally:
        for path in staged.values():
            path.unlink(missing_ok=True)
