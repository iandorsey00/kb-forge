"""Disposable passage vectors. Only the caller's live snapshot defines candidates."""
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import struct
import sys


class VectorCache:
    def __init__(self, path=None):
        self.path = path
        self.memory = {}
        if path:
            if not Path(path).is_absolute() or Path(path).is_symlink():
                raise ValueError("Use an absolute local file path for KNOWLEDGE_CACHE.")
            with closing(sqlite3.connect(path)) as db:
                db.execute("""CREATE TABLE IF NOT EXISTS passage_v1 (
                    partition BLOB, fingerprint BLOB, vector BLOB NOT NULL,
                    PRIMARY KEY(partition, fingerprint)) WITHOUT ROWID""")

    def reconcile(self, partition, active):
        """Remove obsolete rows even for an empty snapshot. Never enumerate evidence."""
        if not self.path:
            current = self.memory.get(partition, {})
            live = {key: current[key] for key in active if key in current}
            if live:
                self.memory[partition] = live
            else:
                self.memory.pop(partition, None)
            return live
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("PRAGMA secure_delete=ON")
            live = {}
            obsolete = []
            for key, blob in db.execute(
                    "SELECT fingerprint, vector FROM passage_v1 WHERE partition=?", (partition,)):
                if key in active and blob and len(blob) % 4 == 0:
                    # Keep packed float32 vectors until the dot product. Avoid retaining
                    # millions of boxed Python floats for large authorized snapshots.
                    live[key] = (memoryview(blob).cast("f") if sys.byteorder == "little" else
                                 struct.unpack(f"<{len(blob)//4}f", blob))
                else:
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
