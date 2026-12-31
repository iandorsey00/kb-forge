"""Disposable passage vectors. Only the caller's live snapshot defines candidates."""
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import struct
import sys
from time import time

from .diagnostics import count


class VectorCache:
    def __init__(self, path=None):
        self.path = path
        self.memory = {}
        self.models = {}
        self.failures = {}
        if path:
            if not Path(path).is_absolute() or Path(path).is_symlink():
                raise ValueError("Use an absolute local file path for KNOWLEDGE_CACHE.")
            with closing(sqlite3.connect(path)) as db:
                db.execute("""CREATE TABLE IF NOT EXISTS retry_v1 (
                    partition BLOB, fingerprint BLOB, attempts INTEGER, retry_at REAL,
                    PRIMARY KEY(partition, fingerprint)) WITHOUT ROWID""")
                db.execute("CREATE TABLE IF NOT EXISTS model_v1 (partition BLOB PRIMARY KEY, digest BLOB)")
                db.execute("""CREATE TABLE IF NOT EXISTS passage_v1 (
                    partition BLOB, fingerprint BLOB, vector BLOB NOT NULL,
                    PRIMARY KEY(partition, fingerprint)) WITHOUT ROWID""")

    def deferred(self, partition, missing, *, prune=True):
        """Only isolated refusals count. Forget withdrawn, changed and repaired inputs."""
        now = time()
        if not self.path:
            failures = self.failures.get(partition, {})
            if prune:
                self.failures[partition] = {k: v for k, v in failures.items() if k in missing}
            return {k for k, (_, until) in failures.items() if k in missing and now < until <= now + 3600}
        with closing(sqlite3.connect(self.path)) as db, db:
            records = dict(db.execute("SELECT fingerprint,retry_at FROM retry_v1 WHERE partition=?", (partition,)))
            if prune:
                db.executemany("DELETE FROM retry_v1 WHERE partition=? AND fingerprint=?",
                               ((partition, k) for k in records if k not in missing))
        return {k for k, until in records.items() if k in missing and now < until <= now + 3600}

    def refused(self, partition, key):
        def next_retry(previous):
            attempts = min(previous + 1, 10)
            delay = 0 if attempts < 3 else min(3600, 60 * 2**(attempts-3))
            return attempts, time() + delay
        if not self.path:
            failures = self.failures.setdefault(partition, {})
            failures[key] = next_retry(failures.get(key, (0, 0))[0])
            return
        with closing(sqlite3.connect(self.path)) as db, db:
            row = db.execute("SELECT attempts FROM retry_v1 WHERE partition=? AND fingerprint=?",
                             (partition, key)).fetchone()
            db.execute("INSERT OR REPLACE INTO retry_v1 VALUES (?, ?, ?, ?)",
                       (partition, key, *next_retry(row[0] if row else 0)))

    def lookup(self, partition, active, *, source=None):
        """Read only currently requested keys. An optional legacy cache is read-only."""
        if not active:
            return {}
        if not source and not self.path:
            current = self.memory.get(partition, {})
            return {k: current[k] for k in active if k in current}
        path = Path(source or self.path)
        if not path.is_absolute() or path.is_symlink():
            raise ValueError("Use an absolute, unlinked cache path.")
        if source and not path.is_file():
            return {}
        live = {}
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
            keys = list(active)
            for offset in range(0, len(keys), 500):
                batch = keys[offset:offset + 500]
                placeholders = ",".join("?" for _ in batch)
                for key, blob in db.execute(
                    f"SELECT fingerprint, vector FROM passage_v1 WHERE partition=? AND fingerprint IN ({placeholders})",
                    (partition, *batch),
                ):
                    if isinstance(blob, bytes) and blob and len(blob) % 4 == 0:
                        live[key] = (memoryview(blob).cast("f") if sys.byteorder == "little" else
                                     struct.unpack(f"<{len(blob)//4}f", blob))
        return live

    def reconcile(self, partition, active, model=None):
        """Remove obsolete rows even for an empty snapshot. Never enumerate evidence."""
        def prune_reason(previous):
            if not active:
                return "empty_snapshot"
            if previous and previous != model:
                return "model_change"
            return "snapshot_change"

        if not self.path:
            current = self.memory.get(partition, {})
            live = {key: current[key] for key in active if key in current}
            count("invalidation", prune_reason(self.models.get(partition)), len(current)-len(live))
            self.models[partition] = model
            if live:
                self.memory[partition] = live
            else:
                self.memory.pop(partition, None)
            return live
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("PRAGMA secure_delete=ON")
            previous = db.execute("SELECT digest FROM model_v1 WHERE partition=?", (partition,)).fetchone()
            reason = prune_reason(previous[0] if previous else None)
            if not previous or previous[0] != model:
                db.execute("INSERT OR REPLACE INTO model_v1 VALUES (?, ?)", (partition, model))
            live = {}
            obsolete = []
            for key, blob in db.execute(
                    "SELECT fingerprint, vector FROM passage_v1 WHERE partition=?", (partition,)):
                if key in active and isinstance(blob, bytes) and blob and len(blob) % 4 == 0:
                    # Keep packed float32 vectors until the dot product. Avoid retaining
                    # millions of boxed Python floats for large authorized snapshots.
                    live[key] = (memoryview(blob).cast("f") if sys.byteorder == "little" else
                                 struct.unpack(f"<{len(blob)//4}f", blob))
                else:
                    if key in active:
                        count("invalid_vectors", "encoding")
                    else:
                        count("invalidation", reason)
                    obsolete.append((partition, key))
            db.executemany("DELETE FROM passage_v1 WHERE partition=? AND fingerprint=?", obsolete)
            return live

    def save(self, partition, batch):
        if not self.path:
            if sum(map(len, self.memory.values())) > 12000:
                self.memory.clear()
            self.memory.setdefault(partition, {}).update(batch)
            for key in batch:
                self.failures.get(partition, {}).pop(key, None)
            return
        with closing(sqlite3.connect(self.path)) as db, db:
            db.executemany("DELETE FROM retry_v1 WHERE partition=? AND fingerprint=?",
                           ((partition, key) for key in batch))
            db.executemany("INSERT OR REPLACE INTO passage_v1 VALUES (?, ?, ?)", (
                (partition, key, struct.pack(f"<{len(vector)}f", *vector))
                for key, vector in batch.items()
            ))


def fingerprint(*parts):
    return sha256(json.dumps(parts, ensure_ascii=False).encode()).digest()
