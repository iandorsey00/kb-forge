"""Locate per-user settings independently of application and collection files."""

import os
from contextlib import contextmanager
from pathlib import Path
import sys
from time import monotonic, sleep


class LocalLockBusy(ValueError):
    pass


def native_io_path(path):
    """Use extended Windows paths for file I/O without requiring a registry setting."""
    if os.name != "nt":
        return Path(path)
    absolute = os.path.abspath(path)
    if absolute.startswith(("\\\\?\\", "\\\\.\\")):
        return Path(absolute)
    if absolute.startswith("\\\\"):
        return Path("\\\\?\\UNC\\" + absolute[2:])
    return Path("\\\\?\\" + absolute)


@contextmanager
def local_process_lock(path, message, *, timeout=0):
    """Use a host-local file lease that the OS releases when the process exits."""
    deadline = monotonic() + timeout
    with path.open("a+b") as stream:
        while True:
            try:
                if os.name == "nt":
                    from msvcrt import LK_NBLCK, locking

                    stream.seek(0)
                    locking(stream.fileno(), LK_NBLCK, 1)
                else:
                    from fcntl import LOCK_EX, LOCK_NB, flock

                    flock(stream.fileno(), LOCK_EX | LOCK_NB)
                break
            except OSError as error:
                if monotonic() >= deadline:
                    raise LocalLockBusy(message) from error
                sleep(0.05)
        yield


def user_config_directory():
    if sys.platform == "win32":
        local = os.environ.get("LOCALAPPDATA")
        return (Path(local) if local else Path.home() / "AppData" / "Local") / "KBForge"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "KBForge"
    config = os.environ.get("XDG_CONFIG_HOME")
    return (Path(config) if config else Path.home() / ".config") / "kbforge"
