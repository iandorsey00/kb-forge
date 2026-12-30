"""Disposable passage vectors. Only the caller's live snapshot defines candidates."""
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import struct
import sys

from .diagnostics import count


class VectorCache:
    def __init__(self, path=None):
        self.path = path
        self.memory = {}
        self.models = {}
        if path:
            if not Path(path).is_absolute() or Path(path).is_symlink():
                raise ValueError("Use an absolute local file path for KNOWLEDGE_CACHE.")
            with closing(sqlite3.connect(path)) as db:
                db.execute("CREATE TABLE IF NOT EXISTS model_v1 (partition BLOB PRIMARY KEY, digest BLOB)")
                db.execute("""CREATE TABLE IF NOT EXISTS passage_v1 (
                    partition BLOB, fingerprint BLOB, vector BLOB NOT NULL,
                    PRIMARY KEY(partition, fingerprint)) WITHOUT ROWID""")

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
            return
        with closing(sqlite3.connect(self.path)) as db, db:
            db.executemany("INSERT OR REPLACE INTO passage_v1 VALUES (?, ?, ?)", (
                (partition, key, struct.pack(f"<{len(vector)}f", *vector))
                for key, vector in batch.items()
            ))


def fingerprint(*parts):
    return sha256(json.dumps(parts, ensure_ascii=False).encode()).digest()
