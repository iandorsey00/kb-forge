"""Index local originals separately from the collection and its published articles."""

import argparse
from collections import Counter, defaultdict
from contextlib import closing, contextmanager
from dataclasses import dataclass
from hashlib import file_digest, sha256
from io import BytesIO
import json
import os
from pathlib import Path
import sqlite3
from stat import S_ISREG
import sys
from tempfile import TemporaryDirectory
from unicodedata import normalize

from .document_batches import BUSY, FORMATS, DocumentBatch, convert_document
from .docx import DOCX_LAYOUT_NOTE, converter_path
from .importing import MAX_SOURCE, Source, digest, portable_markdown
from .local_settings import local_process_lock, native_io_path, user_config_directory
from .pdf_import import extract_pdf
from .repository import Repository, load_article, pandoc
from .source_inventory import SourceUnavailable, inventory_members, modified_ns, read_source
from .source_profiles import EXCLUDED, UNASSIGNED, upgrade

RECORDS = (" FROM records r LEFT JOIN source_assignments a ON a.record_id=r.id "
           "LEFT JOIN source_profiles p ON p.key=a.profile_key "
           "LEFT JOIN source_editorial e ON e.record_id=r.id ")
PROFILE_FIELDS = ("coalesce(a.profile_key, '') AS profile_key, coalesce(a.excluded, 0) AS excluded, "
                  "coalesce(p.label, '') AS profile_label, coalesce(p.preferred_view, 'text') AS preferred_view, "
                  "coalesce(p.template, '') AS profile_template, coalesce(p.strategy, 'editable') AS profile_strategy")

SCHEMA = """
PRAGMA foreign_keys = ON;
CREATE TABLE IF NOT EXISTS records (
    id INTEGER PRIMARY KEY, source_key TEXT NOT NULL UNIQUE,
    active INTEGER NOT NULL DEFAULT 1, fingerprint TEXT NOT NULL,
    name TEXT NOT NULL, names TEXT NOT NULL, extension TEXT NOT NULL,
    title TEXT NOT NULL DEFAULT '', body TEXT NOT NULL DEFAULT '', search_text TEXT NOT NULL DEFAULT '',
    coverage TEXT NOT NULL DEFAULT 'metadata', fidelity TEXT NOT NULL DEFAULT 'unavailable',
    notices TEXT NOT NULL DEFAULT '[]', pending INTEGER NOT NULL DEFAULT 1,
    proposal BLOB, indexed_location INTEGER, indexed_hash TEXT
);
CREATE TABLE IF NOT EXISTS locations (
    id INTEGER PRIMARY KEY, record_id INTEGER NOT NULL REFERENCES records(id),
    file_id INTEGER NOT NULL, source_root TEXT NOT NULL, relative_path TEXT NOT NULL, original_path TEXT NOT NULL,
    permitted_root TEXT NOT NULL, size_bytes INTEGER NOT NULL, modified_ns INTEGER, sha256 TEXT NOT NULL,
    status TEXT NOT NULL, issue TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1,
    UNIQUE(file_id, source_root, relative_path, original_path)
);
CREATE INDEX IF NOT EXISTS locations_record ON locations(record_id, active);
CREATE TABLE IF NOT EXISTS assets (
    record_id INTEGER NOT NULL REFERENCES records(id), name TEXT NOT NULL, content BLOB NOT NULL,
    PRIMARY KEY(record_id, name)
);
CREATE TABLE IF NOT EXISTS article_links (
    record_id INTEGER NOT NULL REFERENCES records(id), article_id TEXT NOT NULL, language TEXT NOT NULL,
    PRIMARY KEY(record_id, article_id, language)
);
CREATE TABLE IF NOT EXISTS former_source_locations (
    record_id INTEGER NOT NULL REFERENCES records(id),
    location_id INTEGER NOT NULL REFERENCES locations(id),
    PRIMARY KEY(record_id, location_id)
);
CREATE TABLE IF NOT EXISTS source_folder_exports (
    destination TEXT PRIMARY KEY, sha256 TEXT NOT NULL, article_id TEXT NOT NULL,
    language TEXT NOT NULL, revision INTEGER NOT NULL
);
"""


def searchable(value):
    return " ".join(normalize("NFKC", value).casefold().split())


def source_folder(root, relative):
    return (Path(root) / relative).parent.as_posix()


def record_scope(query="", *, coverage="", location_status="", profile="", folder="", file_format="", indexing="",
                 eligibility=""):
    terms = searchable(query)[:240].split()[:16]
    conditions = ["r.active = 1", *("instr(r.search_text, ?) > 0" for _ in terms)]
    parameters = list(terms)
    conditions.append("a.excluded = 1" if profile == EXCLUDED else "coalesce(a.excluded, 0) = 0")
    if profile == UNASSIGNED:
        conditions.append("a.profile_key IS NULL")
    elif profile and profile != EXCLUDED:
        conditions.append("a.profile_key = ?")
        parameters.append(profile)
    if coverage:
        conditions.append("r.coverage = ? AND r.pending = 0")
        parameters.append(coverage)
    if indexing:
        conditions.append("r.pending = ?")
        parameters.append(int(indexing == "pending"))
    if eligibility:
        conditions.append("(CASE WHEN e.eligibility_fingerprint=r.fingerprint "
                          "THEN e.eligibility ELSE 'unreviewed' END) = ?")
        parameters.append(eligibility)
    location_filters = []
    if location_status:
        location_filters.append("l.status = ?")
        parameters.append(location_status)
    if folder:
        location_filters.append("instr(rtrim(source_folder(l.source_root, l.relative_path), '/') || '/', ?) = 1")
        parameters.append(folder.rstrip("/") + "/")
    if file_format:
        location_filters.append("source_extension(l.relative_path) = ?")
        parameters.append(file_format)
    if location_filters:
        conditions.append("EXISTS (SELECT 1 FROM locations l WHERE l.record_id = r.id AND l.active = 1 AND "
                          + " AND ".join(location_filters) + ")")
    return RECORDS + "WHERE " + " AND ".join(conditions), parameters


def location_key(row):
    return tuple(row[name] for name in ("file_id", "source_root", "relative_path", "original_path"))


def state(signature):
    return signature.st_size, signature.st_mtime_ns


def resolved_original(root, relative):
    base = Path(root)
    relative = Path(relative)
    if (not base.is_absolute() or relative.anchor or not relative.parts or ".." in relative.parts
            or any(":" in part for part in relative.parts)):
        raise SourceUnavailable("outside roots", "This location is outside the configured source roots.")
    try:
        path = native_io_path(base / relative)
        if path.is_symlink():
            raise SourceUnavailable("outside roots", "This original is a symbolic link.")
        resolved = native_io_path(path.resolve(strict=True))
        if not resolved.is_relative_to(native_io_path(base)) or resolved == native_io_path(base):
            raise SourceUnavailable("outside roots", "This location resolves outside the configured source root.")
        return resolved
    except FileNotFoundError:
        raise SourceUnavailable("missing", "The original is missing.") from None
    except (OSError, RuntimeError):
        raise SourceUnavailable("unreadable", "The original could not be resolved.") from None


@contextmanager
def open_original(root, relative):
    path = resolved_original(root, relative)
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        stream = os.fdopen(os.open(path, flags), "rb")
    except FileNotFoundError:
        raise SourceUnavailable("missing", "The original is missing.") from None
    except OSError:
        raise SourceUnavailable("unreadable", "The original could not be opened.") from None
    with stream:
        try:
            stat = os.fstat(stream.fileno())
        except OSError:
            raise SourceUnavailable("unreadable", "The original could not be inspected.") from None
        if not S_ISREG(stat.st_mode):
            raise SourceUnavailable("unreadable", "The original is not a regular file.")
        yield stream, stat


@dataclass
class CatalogLocation:
    inventory: sqlite3.Row
    name: str
    extension: str
    root: str
    status: str = "available"
    issue: str = ""
    timestamp: int | None = None
    fingerprint: str = ""


def inspect_location(row, name, extension, verified, roots, previous):
    root = roots.get(os.path.normcase(os.path.normpath(row["source_root"])), "")
    location = CatalogLocation(row, name, extension, root)
    try:
        if not root:
            raise SourceUnavailable("outside roots", "Configure this inventory source root before opening the original.")
        if row["status"] != "present":
            status = row["status"] if row["status"] in ("missing", "changed", "unreadable") else "unverified"
            raise SourceUnavailable(status, "Check the source inventory scan.")
        with open_original(root, row["relative_path"]) as (_, stat):
            if (stat.st_size != row["size_bytes"] or
                    abs(stat.st_mtime_ns - modified_ns(row["modified_utc"])) >= 1_000_000):
                raise SourceUnavailable("changed", "The original differs from the source inventory. Refresh the scan.")
            location.timestamp = stat.st_mtime_ns
        if 0 < row["size_bytes"] <= MAX_SOURCE:
            path = resolved_original(root, row["relative_path"])
            earlier = previous.get(location_key(row))
            historical = earlier["sha256"] if earlier and earlier["modified_ns"] == location.timestamp else ""
            location.fingerprint = verified or historical
            data, _ = read_source(path, row["size_bytes"], expected_time=location.timestamp,
                                  expected_hash=location.fingerprint)
            location.fingerprint = sha256(data).hexdigest()
    except SourceUnavailable as error:
        location.status = "unreadable" if error.status == "unavailable" else error.status
        location.issue = str(error)
        earlier = previous.get(location_key(row))
        if earlier and location.status in ("missing", "unverified"):
            location.fingerprint = earlier["sha256"]
    return location


def confirmed_missing(location):
    if location.inventory["status"] != "missing" or not location.root:
        return False
    try:
        resolved_original(location.root, location.inventory["relative_path"])
    except SourceUnavailable as error:
        return error.status == "missing"
    return False


def source_folder_exports(db):
    if not db.execute("SELECT 1 FROM sqlite_schema WHERE name = 'source_folder_exports'").fetchone():
        return {}
    return {path: checksum for path, checksum in db.execute("SELECT destination, sha256 FROM source_folder_exports")}


def export_key(path):
    return os.path.normcase(os.path.normpath(str(path)))


def exclude_folder_exports(db, inspected):
    exports = source_folder_exports(db)
    if not exports:
        return 0
    omitted = 0
    for locations in inspected.values():
        kept = []
        for location in locations:
            key = export_key(native_io_path(Path(location.root) / location.inventory["relative_path"]))
            saved = exports.get(key)
            current = location.fingerprint
            if saved and location.status == "available" and not current:
                try:
                    with open_original(location.root, location.inventory["relative_path"]) as (stream, before):
                        checksum = file_digest(stream, "sha256").hexdigest()
                        if state(before) == state(os.fstat(stream.fileno())):
                            current = checksum
                except (OSError, SourceUnavailable):
                    pass
            if location.status == "available" and saved and saved == current:
                omitted += 1
            else:
                kept.append(location)
        locations[:] = kept
    return omitted


def relocate_sources(db, inspected, previous):
    """Keep the source ID when a complete scan identifies a unique byte-identical move."""
    old = defaultdict(list)
    current = defaultdict(list)
    present = Counter()
    groups = {}
    for group, locations in inspected.items():
        for location in locations:
            key = location_key(location.inventory)
            earlier = previous.get(key)
            if location.status == "available":
                if earlier:
                    present[earlier["record_id"]] += 1
                if location.fingerprint:
                    current[location.fingerprint].append((group, location, earlier))
            elif earlier and earlier["sha256"] and confirmed_missing(location):
                old[earlier["sha256"]].append(earlier)
        groups[group] = db.execute("SELECT id FROM records WHERE source_key = ?", (digest(group),)).fetchone()

    moved = ambiguous = 0
    for fingerprint, origins in old.items():
        matches = current.get(fingerprint, [])
        arrivals = [match for match in matches if match[2] is None or match[2]["status"] != "available"]
        if not arrivals:
            continue
        if len(origins) != 1 or len(matches) != 1 or present[origins[0]["record_id"]]:
            ambiguous += 1
            continue
        origin = origins[0]
        record_id = origin["record_id"]
        group, _, _ = arrivals[0]
        existing = groups[group]
        if existing and existing["id"] != record_id:
            ambiguous += 1
            continue
        db.execute("UPDATE records SET source_key = ? WHERE id = ?", (digest(group), record_id))
        db.execute("INSERT OR IGNORE INTO former_source_locations VALUES (?, ?)", (record_id, origin["id"]))
        moved += 1
    return moved, ambiguous


def retain_duplicate_group_ids(db, inspected, previous):
    """Carry an existing record into a newly discovered exact-copy group."""
    related = defaultdict(set)
    groups_by_record = defaultdict(set)
    for group, locations in inspected.items():
        for location in locations:
            earlier = previous.get(location_key(location.inventory))
            if (earlier and location.status == "available" and location.fingerprint
                    and earlier["sha256"] == location.fingerprint):
                related[group].add(earlier["record_id"])
                groups_by_record[earlier["record_id"]].add(group)
    conflicts = 0
    for group, record_ids in related.items():
        if len(record_ids) != 1:
            conflicts += 1
            continue
        record_id = next(iter(record_ids))
        signature = digest(group)
        if (len(groups_by_record[record_id]) == 1
                and not db.execute("SELECT 1 FROM records WHERE source_key = ?", (signature,)).fetchone()):
            db.execute("UPDATE records SET source_key = ? WHERE id = ?", (signature, record_id))
    return conflicts


class SourceCatalog:
    def __init__(self, repo):
        self.repo = repo
        profile = user_config_directory() / "source-catalogs"
        identity = sha256(os.fsencode(os.path.normcase(str(repo.root)))).hexdigest()
        self.directory = profile.resolve() / identity
        if self.directory.resolve().is_relative_to(repo.root):
            raise ValueError("Keep the private source catalog outside the collection.")
        self.database = self.directory / "sources.sqlite"

    def ready(self):
        return self.database.is_file()

    def lock(self):
        return local_process_lock(native_io_path(self.directory / "index.lock"), "The source catalog is busy. Try again when indexing finishes.")

    def connect(self, *, write=False):
        mode = "rw" if write else "ro"
        if not self.ready():
            raise ValueError("Index an inventory on this workspace before browsing source documents.")
        uri = self.database.as_uri()
        db = sqlite3.connect(uri + "?mode=" + mode, uri=True)
        try:
            upgrade(db, uri, write=write)
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys = ON")
            db.create_function("source_folder", 2, source_folder, deterministic=True)
            db.create_function("source_extension", 1, lambda path: Path(path).suffix.casefold(), deterministic=True)
        except BaseException:
            db.close()
            raise
        return closing(db)

    def initialize(self):
        self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        with closing(sqlite3.connect(native_io_path(self.database))) as db:
            db.executescript(SCHEMA)
            upgrade(db, self.database.as_uri(), write=True)

    def records(self, db, query="", page=1, **filters):
        scope, parameters = record_scope(query, **filters)
        total = db.execute("SELECT count(*)" + scope, parameters).fetchone()[0]
        exact = searchable(query)[:240]
        rows = db.execute(
            "SELECT r.id, r.title, r.name, r.coverage, r.pending, r.body, r.notices, " + PROFILE_FIELDS +
            ", (SELECT count(*) FROM locations l WHERE l.record_id = r.id AND l.active = 1) AS paths, "
            "(SELECT count(*) FROM locations l WHERE l.record_id = r.id AND l.active = 1 "
            "AND l.status = 'available') AS available" + scope +
            " ORDER BY CASE WHEN ? != '' AND instr(r.names, ?) > 0 THEN 0 ELSE 1 END, "
            "r.name COLLATE NOCASE, r.id LIMIT 50 OFFSET ?",
            (*parameters, exact, exact, (page - 1) * 50),
        ).fetchall()
        return rows, total

    def matching_ids(self, db, query="", **filters):
        scope, parameters = record_scope(query, **filters)
        return {row[0] for row in db.execute("SELECT r.id" + scope, parameters)}

    def location_filters(self, db):
        values = db.execute("SELECT DISTINCT source_folder(source_root, relative_path), source_extension(relative_path) "
                            "FROM locations WHERE active = 1").fetchall()
        return sorted({row[0] for row in values}, key=str.casefold), sorted({row[1] for row in values if row[1]})

    def record(self, db, record_id):
        row = db.execute("SELECT r.*, " + PROFILE_FIELDS + RECORDS + "WHERE r.id = ? AND r.active = 1", (record_id,)).fetchone()
        if not row:
            raise ValueError("Choose an indexed source document.")
        return row

    def locations(self, db, record_id):
        return db.execute("SELECT * FROM locations WHERE record_id = ? AND active = 1 ORDER BY "
                          "CASE WHEN status = 'available' THEN 0 ELSE 1 END, id", (record_id,)).fetchall()

    def former_locations(self, db, record_id):
        if not db.execute("SELECT 1 FROM sqlite_schema WHERE name = 'former_source_locations'").fetchone():
            return []
        return db.execute(
            "SELECT DISTINCT l.original_path FROM former_source_locations f JOIN locations l ON l.id = f.location_id "
            "WHERE f.record_id = ? AND (l.active = 0 OR l.record_id != f.record_id) ORDER BY l.original_path",
            (record_id,),
        ).fetchall()

    def location(self, db, record_id, location_id=None):
        rows = self.locations(db, record_id)
        if location_id is None:
            row = next((row for row in rows if row["status"] == "available"), None)
        else:
            row = next((row for row in rows if row["id"] == location_id), None)
        if row is None or row["status"] != "available":
            raise ValueError("No available original was selected. Refresh the local inventory and index.")
        return row

    @contextmanager
    def original(self, row):
        with open_original(row["permitted_root"], row["relative_path"]) as pair:
            stream, stat = pair
            if state(stat) != (row["size_bytes"], row["modified_ns"]):
                raise SourceUnavailable("changed", "The original changed after indexing. Refresh its inventory and index.")
            if row["sha256"]:
                data = stream.read(stat.st_size + 1)
                if sha256(data).hexdigest() != row["sha256"]:
                    raise SourceUnavailable("changed", "The original bytes changed after indexing. Refresh the inventory and index.")
                yield BytesIO(data), stat.st_size
            else:
                yield stream, stat.st_size

    def snapshot(self, row, folder, *, fingerprint=""):
        if not 0 < row["size_bytes"] <= MAX_SOURCE:
            raise ValueError("This operation needs a nonempty original of at most 16 MiB.")
        path = resolved_original(row["permitted_root"], row["relative_path"])
        data, _ = read_source(path, row["size_bytes"], expected_time=row["modified_ns"],
                              expected_hash=fingerprint or row["sha256"])
        snapshot = Path(folder) / ("original" + Path(row["relative_path"]).suffix.lower())
        snapshot.write_bytes(data)
        return snapshot, sha256(data).hexdigest()

    def link(self, db, record_id, article_id, language):
        path = self.repo.article_path(article_id, language)
        load_article(path)
        with db:
            db.execute("INSERT OR IGNORE INTO article_links VALUES (?, ?, ?)", (record_id, article_id, language))
        return path

    def receipt(self, record_id):
        return self.directory / f"import-{record_id}.json"

    def proposal(self, db, record, edition):
        if not record["proposal"]:
            raise ValueError("This source has no editable conversion. Open the original to review its content.")
        assets = dict(db.execute("SELECT name, content FROM assets WHERE record_id = ?", (record["id"],)))
        origin = record["extension"].removeprefix(".") + ":" + record["indexed_hash"]
        return Source({"source.md": edition}, assets, origin)

    def seed(self, db, inventory, approved_roots, selected, ocr):
        roots = {}
        for root in approved_roots:
            absolute = root.expanduser().absolute()
            resolved = absolute.resolve(strict=True)
            if not resolved.is_dir():
                raise ValueError("Every configured source root must be a directory.")
            roots[os.path.normcase(os.path.normpath(str(absolute)))] = str(resolved)
        groups = {}
        for group, row, path, extension, verified in inventory_members(inventory):
            groups.setdefault(group, []).append((row, path.name, extension, verified))
        known = {row["file_id"] for members in groups.values() for row, *_ in members}
        if selected - known:
            raise ValueError("Choose file IDs listed by the local inventory.")
        if selected:
            groups = {group: members for group, members in groups.items()
                      if any(row["file_id"] in selected for row, *_ in members)}
        previous = {location_key(row): row for row in db.execute("SELECT * FROM locations WHERE active = 1")}
        inspected = {group: [inspect_location(*member, roots, previous) for member in members]
                     for group, members in groups.items()}
        omitted = exclude_folder_exports(db, inspected)
        compared = ("record_id", "status", "size_bytes", "modified_ns", "sha256")
        current = {}
        with db:
            regrouping = retain_duplicate_group_ids(db, inspected, previous) if not selected else 0
            moved, ambiguous = relocate_sources(db, inspected, previous) if not selected else (0, 0)
            former = {location_key(row) for row in db.execute(
                "SELECT l.* FROM locations l JOIN former_source_locations f ON f.location_id = l.id"
            )}
            db.execute("UPDATE records SET active = 0")
            db.execute("UPDATE locations SET active = 0")
            for group, locations in inspected.items():
                locations = [location for location in locations if
                             location.inventory["status"] == "present" or location_key(location.inventory) not in former]
                if not locations:
                    continue
                record_id = self.seed_record(db, group, locations, ocr)
                for location in locations:
                    row = location.inventory
                    key = location_key(row)
                    current[key] = (record_id, location.status, row["size_bytes"], location.timestamp, location.fingerprint)
                    db.execute(
                        "INSERT INTO locations (file_id, source_root, relative_path, original_path, record_id, "
                        "permitted_root, size_bytes, modified_ns, sha256, status, issue) VALUES (?,?,?,?,?,?,?,?,?,?,?) "
                        "ON CONFLICT(file_id, source_root, relative_path, original_path) DO UPDATE SET "
                        "active=1, record_id=excluded.record_id, permitted_root=excluded.permitted_root, "
                        "size_bytes=excluded.size_bytes, modified_ns=excluded.modified_ns, "
                        "sha256=excluded.sha256, status=excluded.status, issue=excluded.issue",
                        (*key, record_id, location.root, row["size_bytes"], location.timestamp, location.fingerprint,
                         location.status, location.issue),
                    )
        return {"new_paths": len(current.keys() - previous.keys()),
                "removed_paths": 0 if selected else len(previous.keys() - current.keys()),
                "moved_paths": moved, "move_matches_needing_review": ambiguous,
                "duplicate_groups_needing_review": regrouping,
                "published_copies_skipped": omitted,
                "updated_paths": sum(tuple(previous[key][field] for field in compared) != current[key]
                                     for key in current.keys() & previous.keys())}

    def seed_record(self, db, group, locations, ocr):
        representative = next((value for value in locations if value.status == "available"
                               and value.extension in FORMATS and Path(value.name).suffix.lower() == value.extension),
                              locations[0])
        name, extension = representative.name, representative.extension
        names = searchable(" ".join(value.name for value in locations))
        source_key = digest(group)
        fingerprint = digest([ocr, [(location_key(value.inventory), value.inventory["size_bytes"], value.root,
                                     value.timestamp, value.status, value.fingerprint) for value in locations]])
        previous = db.execute("SELECT id, fingerprint FROM records WHERE source_key = ?", (source_key,)).fetchone()
        if previous is None:
            return db.execute(
                "INSERT INTO records (source_key, fingerprint, name, names, extension, search_text) "
                "VALUES (?, ?, ?, ?, ?, ?)", (source_key, fingerprint, name, names, extension, names),
            ).lastrowid
        record_id = previous["id"]
        if previous["fingerprint"] != fingerprint:
            former_names = " ".join(Path(row["original_path"]).name for row in self.former_locations(db, record_id))
            names = searchable(f"{names} {former_names}")
            db.execute("DELETE FROM assets WHERE record_id = ?", (record_id,))
            db.execute("UPDATE records SET fingerprint=?, name=?, names=?, extension=?, search_text=?, title='', body='', "
                       "coverage='metadata', fidelity='unavailable', pending=1, notices='[]', proposal=NULL, "
                       "indexed_location=NULL, indexed_hash=NULL WHERE id=?",
                       (fingerprint, name, names, extension, names, record_id))
        db.execute("UPDATE records SET active = 1 WHERE id = ?", (record_id,))
        return record_id

    def index(self, inventory, roots, selected, ocr, retry):
        self.initialize()
        profile = DocumentBatch(self.repo.root).profile
        profile.mkdir(parents=True, exist_ok=True, mode=0o700)
        with self.lock(), local_process_lock(profile / "conversion.lock", BUSY), self.connect(write=True) as db:
            changes = self.seed(db, inventory, roots, selected, ocr)
            if retry:
                with db:
                    db.execute("UPDATE records SET pending = 1 WHERE active = 1 AND (coverage != 'full' OR fidelity = 'review')")
            for record in db.execute("SELECT * FROM records WHERE active = 1 AND pending = 1 ORDER BY id").fetchall():
                self.index_record(db, record, ocr)
            return self.summary(db), changes

    def index_record(self, db, record, ocr):
        record_id = record["id"]
        notices = []
        coverage, fidelity = "metadata", "unavailable"
        title, body, fingerprint = "", "", None
        proposal, location_id = None, None
        try:
            locations = self.locations(db, record_id)
            if not any(row["status"] == "available" for row in locations):
                raise ValueError("No original is available for extraction. Check the saved locations.")
            if record["extension"] not in FORMATS or Path(record["name"]).suffix.lower() != record["extension"]:
                raise ValueError("This format has metadata search only. Open the original in its native application.")
            wanted = [row for row in locations if row["status"] == "available"
                      and Path(row["relative_path"]).name == record["name"]]
            if not wanted:
                raise ValueError("No supported original is available for extraction.")
            row = wanted[0]
            location_id = row["id"]
            with TemporaryDirectory(dir=self.directory) as temporary:
                snapshot, fingerprint = self.snapshot(row, temporary)
                proposal, title, body, coverage, fidelity, notices = extract(snapshot, record["name"], ocr)
        except SourceUnavailable as error:
            notices.append(str(error))
            if location_id:
                with db:
                    db.execute("UPDATE locations SET status=?, issue=? WHERE id=?",
                               ("unreadable" if error.status == "unavailable" else error.status, str(error), location_id))
        except (ValueError, OSError) as error:
            notices.append(str(error))
        edition = next(iter(proposal.editions.values())) if proposal else None
        with db:
            db.execute("UPDATE records SET title=?, body=?, search_text=?, coverage=?, fidelity=?, notices=?, pending=0, "
                       "proposal=?, indexed_location=?, indexed_hash=? WHERE id=?",
                       (title, body, searchable(" ".join((record["names"], title, body))), coverage, fidelity,
                        json.dumps(notices), edition, location_id, fingerprint, record_id))
            db.execute("DELETE FROM assets WHERE record_id = ?", (record_id,))
            if proposal:
                db.executemany("INSERT INTO assets VALUES (?, ?, ?)",
                               ((record_id, name, data) for name, data in proposal.assets.items()))

    def summary(self, db):
        coverage = Counter({"full": 0, "partial": 0, "metadata": 0})
        coverage.update(dict(db.execute("SELECT coverage, count(*) FROM records WHERE active = 1 GROUP BY coverage")))
        locations = dict(db.execute("SELECT status, count(*) FROM locations WHERE active = 1 GROUP BY status"))
        unavailable_records = db.execute(
            "SELECT count(*) FROM records r WHERE active=1 AND NOT EXISTS (SELECT 1 FROM locations l "
            "WHERE l.active=1 AND l.record_id=r.id AND l.status='available')").fetchone()[0]
        pending = db.execute("SELECT count(*) FROM records WHERE active=1 AND pending=1").fetchone()[0]
        excluded = db.execute("SELECT count(*) FROM source_assignments a JOIN records r ON r.id=a.record_id "
                              "WHERE r.active=1 AND a.excluded=1").fetchone()[0]
        return {"records": sum(coverage.values()), "original_paths": sum(locations.values()), "coverage": dict(coverage),
                "unavailable_paths": sum(count for status, count in locations.items() if status != "available"),
                "unavailable_records": unavailable_records, "path_status": locations, "pending_records": pending,
                "excluded_records": excluded}


def extract(path, filename, ocr):
    if path.suffix == ".pdf":
        notices = []
        try:
            result = extract_pdf(path, filename, cancelled=lambda: False, ocr_language=ocr)
        except ValueError as error:
            if not ocr:
                raise
            notices.append(str(error))
            result = extract_pdf(path, filename, cancelled=lambda: False)
        return (result.proposal, result.title, result.text, "partial" if notices and result.text else result.coverage,
                "review" if result.loss or notices or not result.proposal else "standard", notices + result.warnings)
    proposal, warnings, table_review, _ = convert_document(path, filename, program=converter_path(), cancelled=lambda: False)
    metadata, body = portable_markdown(next(iter(proposal.editions.values())))
    review = bool(table_review or any(warning != DOCX_LAYOUT_NOTE for warning in warnings))
    notices = list(warnings)
    if table_review:
        notices.append("Compare converted tables with the original Word document.")
    # Word proposals need a layout review even when all body text was extracted.
    if DOCX_LAYOUT_NOTE not in notices:
        notices.append(DOCX_LAYOUT_NOTE)
    try:
        text = pandoc(body, "plain").strip()
    except ValueError:
        notices.append("Some Word formatting remains in the searchable text.")
        text, review = body, True
    if not text:
        notices.append("This Word document has no searchable text.")
    return proposal, metadata["title"], text, ("partial" if review else "full") if text else "metadata", "review", notices


def main(argv):
    parser = argparse.ArgumentParser(prog="python -m kbforge source-catalog",
                                     description="Index document sources for a local KB Forge collection.")
    parser.add_argument("collection", type=Path)
    actions = parser.add_subparsers(dest="action", required=True)
    index = actions.add_parser("index", help="Index a read-only inventory for this workspace")
    index.add_argument("--inventory", type=Path)
    index.add_argument("--source-root", type=Path, action="append", required=True)
    index.add_argument("--file-id", type=int, action="append", default=[], help="Index only the selected inventory groups")
    index.add_argument("--ocr-language", choices=("off", "eng", "chi_sim"), default="off")
    index.add_argument("--retry", action="store_true", help="Retry extraction for sources with text or fidelity warnings")
    scan = actions.add_parser("scan", help="Rescan original folders in place and update their private source catalog")
    scan.add_argument("--source-root", type=Path, action="append", required=True)
    scan.add_argument("--ocr-language", choices=("off", "eng", "chi_sim"), default="off")
    scan.add_argument("--retry", action="store_true", help="Retry incomplete source extractions")
    actions.add_parser("status", help="Print catalog and coverage counts")
    publish = actions.add_parser("publish-beside", help="Export published article PDFs beside their originals")
    publish.add_argument("--profile", required=True, help="Source profile key or label")
    publish.add_argument("--article-id", action="append", default=[], help="Limit the batch to these article IDs")
    publish.add_argument("--apply", action="store_true", help="Prompt to publish the previewed batch")
    publish.add_argument("--include-originals", action="store_true", help="Also export revision-named copies of original PDFs")
    args = parser.parse_args(argv)
    try:
        catalog = SourceCatalog(Repository(args.collection.expanduser()))
        if args.action == "scan":
            from .source_scan import approved_roots, scan_inventory

            roots = approved_roots(args.source_root)
            if any(catalog.directory.is_relative_to(root) for root in roots):
                raise ValueError("Choose source folders outside the private catalog storage tree.")
            inventory = catalog.directory / "root-inventory.sqlite"
            report = scan_inventory(inventory, roots)
            language = "" if args.ocr_language == "off" else args.ocr_language
            summary, changes = catalog.index(inventory, roots, set(), language, args.retry)
            print(json.dumps({**report, **summary, "fresh_scan_changes": changes}, indent=2))
        elif args.action == "index":
            inventory = (args.inventory or user_config_directory() / "SourceInventory.sqlite").expanduser()
            language = "" if args.ocr_language == "off" else args.ocr_language
            summary, changes = catalog.index(inventory, args.source_root, set(args.file_id), language, args.retry)
            print(json.dumps({**summary, "fresh_scan_changes": changes}, indent=2))
        elif args.action == "publish-beside":
            from .source_folder_publication import publish_beside

            publish_beside(catalog, args.profile, set(args.article_id), apply=args.apply,
                           include_originals=args.include_originals)
        else:
            with catalog.connect() as db:
                print(json.dumps(catalog.summary(db), indent=2))
    except (ValueError, OSError, sqlite3.Error) as error:
        print(f"KB Forge: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("KB Forge: Indexing interrupted. Run the same command to resume.", file=sys.stderr)
        return 130
    return 0
