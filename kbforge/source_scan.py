"""Maintain a private inventory of originals without moving or rewriting them."""

from collections import Counter
from contextlib import closing
from datetime import datetime, timezone
from hashlib import file_digest
import os
from pathlib import Path
import sqlite3
from stat import S_ISREG

from .local_settings import local_process_lock, native_io_path

FORMATS = {".pdf", ".docx", ".doc", ".docm"}
SCHEMA = """
CREATE TABLE IF NOT EXISTS scan_locations (
    file_id INTEGER PRIMARY KEY,
    source_root TEXT NOT NULL,
    relative_path TEXT NOT NULL,
    original_path TEXT NOT NULL,
    extension TEXT NOT NULL,
    size_bytes INTEGER NOT NULL,
    modified_ns INTEGER NOT NULL,
    status TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    UNIQUE(source_root, relative_path)
);
CREATE VIEW IF NOT EXISTS inventory AS
    SELECT file_id, source_root, relative_path, original_path, extension, size_bytes,
           strftime('%Y-%m-%dT%H:%M:%fZ', modified_ns / 1e9, 'unixepoch') AS modified_utc, status
    FROM scan_locations;
CREATE VIEW IF NOT EXISTS verified_duplicates AS
    SELECT file_id, size_bytes, sha256 FROM scan_locations
    WHERE sha256 != '' AND status IN ('present', 'missing')
      AND (size_bytes, sha256) IN (
          SELECT size_bytes, sha256 FROM scan_locations
          WHERE sha256 != '' AND status IN ('present', 'missing')
          GROUP BY size_bytes, sha256 HAVING count(*) > 1
      );
"""


def approved_roots(paths):
    roots = []
    for entry in paths:
        root = entry.expanduser().resolve(strict=True)
        if not root.is_dir() or any(root.is_relative_to(other) or other.is_relative_to(root) for other in roots):
            raise ValueError("Choose distinct source-root folders without overlapping trees.")
        roots.append(root)
    return roots


def read_location(path, prior):
    try:
        current = path.stat()
        if not S_ISREG(current.st_mode):
            return None
        # Verify every original's bytes. Matching timestamps alone can hide edits.
        with path.open("rb") as stream:
            before = os.fstat(stream.fileno())
            checksum = file_digest(stream, "sha256").hexdigest()
            after = os.fstat(stream.fileno())
        if (current.st_size, current.st_mtime_ns) != (before.st_size, before.st_mtime_ns) or (
            before.st_size, before.st_mtime_ns
        ) != (after.st_size, after.st_mtime_ns):
            return after.st_size, after.st_mtime_ns, "changed", ""
        return after.st_size, after.st_mtime_ns, "present", checksum
    except OSError:
        return (prior["size_bytes"], prior["modified_ns"], "unreadable", "") if prior else (0, 0, "unreadable", "")


def scan_inventory(database, roots):
    """Keep the last observation of a path and distinguish incomplete walks from removals."""
    roots = approved_roots(roots)
    database.parent.mkdir(parents=True, exist_ok=True)
    with local_process_lock(database.with_suffix(".lock"), "Another source scan is active."), closing(sqlite3.connect(database)) as db:
        db.row_factory = sqlite3.Row
        db.executescript(SCHEMA)
        existing = db.execute("SELECT * FROM scan_locations ORDER BY file_id").fetchall()
        previous = {(row["source_root"], row["relative_path"]): row for row in existing}
        if set(row["source_root"] for row in existing) - set(map(str, roots)):
            raise ValueError("Rescan the previously configured roots together so their mappings stay available.")
        changes = Counter()
        with db:
            for root in roots:
                found, failures = set(), []
                for parent, directories, files in os.walk(native_io_path(root), followlinks=False, onerror=failures.append):
                    directory = Path(parent)
                    directories[:] = sorted(item for item in directories
                                             if not (directory / item).is_symlink()
                                             and not getattr(directory / item, "is_junction", lambda: False)())
                    for name in sorted(files):
                        path = directory / name
                        if path.suffix.lower() not in FORMATS or path.is_symlink():
                            continue
                        relative = str(path.relative_to(native_io_path(root)))
                        key = str(root), relative
                        prior = previous.get(key)
                        observation = read_location(path, prior)
                        if observation is None:
                            continue
                        found.add(key)
                        size, timestamp, status, checksum = observation
                        if prior is None:
                            changes["new_paths"] += 1
                        elif status == "present" and prior["sha256"] != checksum:
                            changes["changed_paths"] += 1
                        elif status == "present" and prior["status"] != "present":
                            changes["restored_paths"] += 1
                        else:
                            changes["unchanged_paths" if status == "present" else status + "_paths"] += 1
                        db.execute(
                            """INSERT INTO scan_locations(source_root, relative_path, original_path, extension,
                                                          size_bytes, modified_ns, status, sha256)
                               VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                               ON CONFLICT(source_root, relative_path) DO UPDATE SET
                                 size_bytes=excluded.size_bytes, modified_ns=excluded.modified_ns,
                                 status=excluded.status, sha256=excluded.sha256""",
                            (*key, str(root / relative), path.suffix.lower(), size, timestamp, status, checksum),
                        )
                for key, prior in previous.items():
                    if key[0] == str(root) and key not in found:
                        status = "unverified" if failures else "missing"
                        if prior["status"] != status:
                            changes[status + "_paths"] += 1
                        db.execute("UPDATE scan_locations SET status=? WHERE file_id=?", (status, prior["file_id"]))
                changes["scan_errors"] += len(failures)
        states = dict(db.execute("SELECT status, count(*) FROM scan_locations GROUP BY status"))
    return {"scanned_on": datetime.now(timezone.utc).isoformat(), "paths_by_status": states, "scan_changes": dict(changes)}
