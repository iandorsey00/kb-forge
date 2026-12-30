"""Optional catalog hints. Only live, exact snapshot matches can supply hints."""
from contextlib import closing, contextmanager
from pathlib import Path
import json
import re
import sqlite3
from threading import Condition, Event, Thread
from time import time

from .cache import fingerprint
from .safety import DIRECTIVE

VERSION = "catalog-1"
SECRET = re.compile(r"(?i)(?:password|api[-_ ]?key|authorization|secret|access token|密码)\s*[:=]|bearer\s+\S+")


def clean(text):
    lines = []
    for line in text.splitlines():
        if SECRET.search(line) or DIRECTIVE.search(line):
            continue
        line = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", line)
        line = re.sub(r"(?:https?://|file:|[A-Za-z]:[\\/]|\\\\|(?<!\S)/)\S+", "", line)
        lines.append(line.strip())
    return "\n".join(lines).strip()


def sample(doc, budget):
    parts = [clean(s["heading"] + "\n" + s["text"]) for s in doc["sections"]]
    text = "\n".join(parts)
    if len(text) <= budget:
        return text, False
    # Sample across the whole document, including the final page.
    width = budget // 10 - 1
    return "\n".join(text[i:i+width] for i in
                     (n * (len(text)-width)//9 for n in range(10))), True


class Catalog:
    """Dedicated private database per collection. One worker per local service."""
    def __init__(self, path, collection, provider):
        if not collection or not Path(path).is_absolute() or Path(path).is_symlink():
            raise ValueError("Use an absolute private summary cache and collection identifier")
        self.path, self.collection, self.provider = path, collection, provider
        self.gate = Condition()
        self.waiting = 0
        self.stop = Event()
        self.worker = None
        self.active = None
        self.state = {}
        with closing(sqlite3.connect(path)) as db:
            db.execute("""CREATE TABLE IF NOT EXISTS summary_v1 (
                scope BLOB, article BLOB, identity BLOB, hint TEXT, checksum BLOB,
                sampled INTEGER, failures INTEGER, updated REAL,
                PRIMARY KEY(scope,article)) WITHOUT ROWID""")

    @contextmanager
    def interactive(self):
        with self.gate:
            self.waiting += 1
        try:
            yield
        finally:
            with self.gate:
                self.waiting -= 1
                self.gate.notify_all()

    def snapshot(self, docs, scope, language):
        digest = self.provider.generation_identity()
        if not digest:
            raise ValueError("No installed model digest")
        partition = fingerprint(self.collection, scope, language)
        active = {fingerprint(d["id"]): (fingerprint(VERSION, digest, json.dumps(d, sort_keys=True)), d)
                  for d in docs if d["language"] == language and
                  (d["status"] == "published" or scope == "review" and d["status"] == "draft")}
        return partition, active, digest

    def lookup(self, snapshot, prune=False):
        scope, active, _ = snapshot
        building = self.active
        if prune and building and scope == building[0] and (
                active.keys() != building[1].keys() or
                any(key != building[1][k][0] for k,(key,_) in active.items())):
            # Abort stale indexing if a newer chat snapshot differs.
            self.stop.set()
        hits, failures, stale = {}, {}, []
        sampled = updated = 0
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("PRAGMA secure_delete=ON")
            for k, key, hint, check, partial, count, stamp in db.execute(
                    "SELECT article,identity,hint,checksum,sampled,failures,updated FROM summary_v1 WHERE scope=?", (scope,)):
                if k in active and active[k][0] == key:
                    if (isinstance(hint, str) and 0 < len(hint) <= 900 and
                            fingerprint(key.hex(), hint) == check and partial in (0, 1) and isinstance(stamp, (int, float))):
                        hits[active[k][1]["id"]] = hint
                        sampled += partial
                        updated = max(updated, stamp)
                        continue
                    if hint is None and isinstance(count, int) and 0 < count <= 3:
                        failures[k] = count
                        continue
                stale.append((scope, k))
            if prune:
                db.executemany("DELETE FROM summary_v1 WHERE scope=? AND article=?", stale)
        stats = dict(eligible=len(active), completed=len(hits), failed=len(failures), stale=len(stale),
                     pending=len(active)-len(hits)-len(failures), sampled=sampled, last_update=updated)
        return hits, failures, stats

    def control(self, action, docs=(), language="en-US", scope="review"):
        # Model identity can require network I/O on loopback. Never hold
        # the interactive priority gate while checking it.
        if action in ("start", "resume", "retry", "inspect"):
            snapshot = self.snapshot(docs, scope, language)
        with self.gate:
            running = bool(self.worker and self.worker.is_alive())
            if action in ("pause", "cancel"):
                self.stop.set()
                self.gate.notify_all()
            elif action in ("start", "resume", "retry", "inspect"):
                if running:
                    raise ValueError("Index busy")
                hits, failed, self.state = self.lookup(snapshot, prune=action != "inspect")
                if action != "inspect":
                    self.stop.clear()
                    self.active = snapshot
                    self.worker = Thread(target=self.build, args=(snapshot, hits, failed, action == "retry"), daemon=True)
                    self.worker.start()
                    running = True
            elif action != "status":
                raise ValueError("Unknown command")
            return dict(self.state, running=running, paused=self.stop.is_set())

    def build(self, snapshot, hits, failed, retry):
        partition, active, model = snapshot
        try:
            for k, (key, doc) in active.items():
                if doc["id"] in hits or failed.get(k, 0) >= 3 and not retry:
                    continue
                with self.gate:
                    self.gate.wait_for(lambda: not self.waiting or self.stop.is_set())
                    if self.stop.is_set():
                        return
                text, partial = sample(doc, max(300, (self.provider.context - 1400)*2//3))
                try:
                    if self.provider.generation_identity() != model:
                        raise RuntimeError("Model changed")
                    hint = self.provider.summarize(clean(doc["title"]), text)
                    if self.provider.generation_identity() != model:
                        raise RuntimeError("Model changed")
                    if not isinstance(hint, str) or not 0 < len(hint.strip()) <= 900 or clean(hint) != hint:
                        raise ValueError()
                    count = 0
                except (ValueError, OSError, LookupError, TypeError):
                    hint, count = None, min(3, failed.get(k, 0)+1)
                if self.stop.is_set():
                    return
                with closing(sqlite3.connect(self.path)) as db, db:
                    db.execute("INSERT OR REPLACE INTO summary_v1 VALUES (?,?,?,?,?,?,?,?)",
                               (partition, k, key, hint, fingerprint(key.hex(), hint), partial, count, time()))
                self.state = self.lookup(snapshot)[2]
                if self.stop.wait(.1):
                    return
        except Exception:
            self.state = dict(self.state, interrupted=True)
        finally:
            self.active = None
