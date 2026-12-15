"""Publish complete reports without replacing an existing destination."""

from contextlib import contextmanager
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from .research_control import check_cancelled


class ExportWriteError(OSError):
    """A report could not be created at its requested destination."""


@contextmanager
def open_export(target, mode, *, cancel=None, **options):
    try:
        check_cancelled(cancel)
        with TemporaryDirectory(prefix=".ncrash-export-", dir=target.parent) as directory:
            partial = Path(directory) / target.name
            with partial.open(mode, **options) as stream:
                yield stream
            check_cancelled(cancel)
            if os.name == "nt":
                partial.rename(target)
            else:
                os.link(partial, target)
    except FileExistsError:
        raise
    except OSError:
        raise ExportWriteError("Report export could not be written. Choose a writable destination and retry.") from None
