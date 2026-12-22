"""Messages: short ones on screen, the same ones with times and details in the log file."""
import logging
import sys
from contextlib import contextmanager
from pathlib import Path

log = logging.getLogger("etl_cleaner")


@contextmanager
def run_logging(path: Path):
    """Send information to stdout, problems to stderr, and everything to the log file."""
    to_file = logging.FileHandler(path, encoding="utf-8")
    to_file.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    out, err = logging.StreamHandler(sys.stdout), logging.StreamHandler(sys.stderr)
    out.setLevel(logging.INFO)
    out.addFilter(lambda record: record.levelno < logging.WARNING)
    err.setLevel(logging.WARNING)
    log.setLevel(logging.DEBUG)
    log.propagate = False
    handlers = [to_file, out, err]
    for handler in handlers:
        log.addHandler(handler)
    try:
        yield
    finally:
        for handler in handlers:
            log.removeHandler(handler)
            handler.close()
