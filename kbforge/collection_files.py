"""Stage collection writes with the destination tree's inherited Windows ACL."""

from contextlib import contextmanager
import os
from pathlib import Path
from shutil import rmtree
from tempfile import TemporaryDirectory
from uuid import uuid4


@contextmanager
def collection_staging(parent, prefix):
    """Windows mode 0700 gives TemporaryDirectory a private ACL in Python 3.13."""
    if os.name != "nt":
        with TemporaryDirectory(dir=parent, prefix=prefix, ignore_cleanup_errors=True) as directory:
            yield Path(directory)
        return
    directory = Path(parent) / (prefix + uuid4().hex[:16])
    directory.mkdir()  # The collection operator controls the parent ACL.
    try:
        yield directory
    finally:
        rmtree(directory, ignore_errors=True)
