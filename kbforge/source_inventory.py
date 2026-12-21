"""Read the local inventory views and fingerprint eligible source files."""

from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
import os
from pathlib import Path
import re
import sqlite3
from stat import S_ISREG

from .document_batches import FORMATS
from .importing import MAX_SOURCE
from .local_settings import native_io_path

SHA256 = re.compile(r"[0-9a-f]{64}")
EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


class SourceUnavailable(ValueError):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def modified_ns(value):
    try:
        timestamp = datetime.fromisoformat(value)
        if timestamp.tzinfo is None:
            raise ValueError
        delta = timestamp - EPOCH
    except (TypeError, ValueError, OverflowError):
        raise ValueError("Inventory entries need a valid UTC modification time.") from None
    return ((delta.days * 86400 + delta.seconds) * 1_000_000 + delta.microseconds) * 1000


def read_source(path, size, *, inventory_time=None, expected_time=None, expected_hash=None):
    """Read one bounded snapshot. The converter only sees this verified copy."""
    path = native_io_path(path)
    try:
        if path.is_symlink():
            raise SourceUnavailable("unavailable", "The source is a symbolic link.")
        flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOFOLLOW", 0)
        with os.fdopen(os.open(path, flags), "rb") as stream:
            before = os.fstat(stream.fileno())
            if not S_ISREG(before.st_mode):
                raise SourceUnavailable("unavailable", "The source is not a regular file.")
            if before.st_size != size:
                raise SourceUnavailable("changed", "The source size differs from the saved inventory.")
            if expected_time is not None and before.st_mtime_ns != expected_time:
                raise SourceUnavailable("changed", "The source modification time differs from the migration plan.")
            # The inventory view rounds SQLite timestamps to milliseconds.
            if inventory_time is not None and abs(before.st_mtime_ns - inventory_time) >= 1_000_000:
                raise SourceUnavailable("changed", "The source modification time differs from the saved inventory.")
            data = stream.read(MAX_SOURCE + 1)
            after = os.fstat(stream.fileno())
    except FileNotFoundError:
        raise SourceUnavailable("missing", "The source file is missing.") from None
    except OSError:
        raise SourceUnavailable("unavailable", "The source could not be read. Check its access and local availability.") from None
    if (len(data) != size or (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns)
            or (expected_hash and sha256(data).hexdigest() != expected_hash)):
        raise SourceUnavailable("changed", "The source bytes changed since the inventory or migration plan.")
    return data, before.st_mtime_ns


def inventory_rows(database):
    if not database.is_file():
        raise ValueError("The source inventory database could not be found.")
    try:
        with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as connection:
            connection.row_factory = sqlite3.Row
            connection.execute("BEGIN")
            locations = list(connection.execute(
                "SELECT file_id, source_root, relative_path, original_path, extension, size_bytes, modified_utc, status "
                "FROM inventory ORDER BY source_root, relative_path, file_id"
            ))
            verified = {}
            for file_id, size, raw_hash in connection.execute("SELECT file_id, size_bytes, sha256 FROM verified_duplicates"):
                fingerprint = raw_hash.lower() if isinstance(raw_hash, str) else ""
                if not SHA256.fullmatch(fingerprint):
                    raise ValueError("The verified duplicate view contains an invalid SHA-256 value.")
                prior = verified.setdefault(file_id, (size, fingerprint))
                if prior != (size, fingerprint):
                    raise ValueError("The verified duplicate view disagrees about a source file.")
    except sqlite3.Error as error:
        raise ValueError("Could not read the inventory and verified_duplicates views. Check the SQLite inventory schema.") from error
    if not locations:
        raise ValueError("The source inventory contains no locations.")
    return locations, verified


def inventory_members(database):
    locations, verified = inventory_rows(database)
    for row in locations:
        file_id = row["file_id"]
        if type(file_id) is not int:
            raise ValueError("Inventory file IDs must be integers.")
        root, relative = Path(row["source_root"]), Path(row["relative_path"])
        original = Path(row["original_path"])
        if not root.is_absolute() or not original.is_absolute() or relative.anchor or not relative.parts or ".." in relative.parts:
            raise ValueError("The inventory contains an invalid source root or relative path.")
        path = root / relative
        size = row["size_bytes"]
        if type(size) is not int or size < 0:
            raise ValueError("Inventory file sizes must be nonnegative byte counts.")
        fingerprint = ""
        if file_id in verified and verified[file_id][0] == size:
            fingerprint = verified[file_id][1]
        group = ("verified", size, fingerprint) if fingerprint else ("file", file_id)
        suffix = str(row["extension"]).lower()
        suffix = "." + suffix.lstrip(".")
        yield group, row, path, suffix, fingerprint


def plan_inventory(database):
    groups = {}
    for group, row, path, suffix, fingerprint in inventory_members(database):
        file_id, size = row["file_id"], row["size_bytes"]
        status, message, timestamp, actual = "eligible", "", None, ""
        if row["status"] != "present":
            status, message = ("missing" if row["status"] == "missing" else "unverified"), "Check the inventory scan status."
        elif suffix not in FORMATS or path.suffix.lower() != suffix:
            status, message = "unsupported", "Review this format manually. Conversion supports DOCX and PDF."
        elif not 0 < size <= MAX_SOURCE:
            status, message = "size_limit", "Conversion requires a nonempty file of at most 16 MiB."
        else:
            try:
                data, timestamp = read_source(path, size, inventory_time=modified_ns(row["modified_utc"]),
                                              expected_hash=fingerprint)
                actual = sha256(data).hexdigest()
            except SourceUnavailable as error:
                status, message = error.status, str(error)
        groups.setdefault(group, []).append((
            file_id, row["source_root"], row["relative_path"], row["original_path"], str(path), suffix, size, row["status"],
            status, message, timestamp, actual,
        ))
    return groups
