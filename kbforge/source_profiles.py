"""Collection-private definitions, assignments, and reviewed changes to source profiles."""

from contextlib import closing
import csv
from io import StringIO
import json
import os
import re
import sqlite3
from time import time
from unicodedata import normalize
from uuid import uuid4

from .presentation import MODES

VIEWS = {
    "text": "Extracted text",
    "original": "Original document",
    "preview": "Rendered page preview",
}
STRATEGIES = {"editable": "Editable text", "compact": "Compact reference", "original-pdf": "Original PDF"}
UNASSIGNED, EXCLUDED, RESTORE = "@unassigned", "@excluded", "@restore"
STATES = {"unassigned": UNASSIGNED, "excluded": EXCLUDED, "restore": RESTORE}
KEY = re.compile(r"[a-z][a-z0-9_-]{0,47}")
MAX_CSV = 512 * 1024
MAX_ROWS = 5000
PREVIEW_SECONDS = 60 * 60

SCHEMA = """
CREATE TABLE IF NOT EXISTS source_profiles (
    key TEXT PRIMARY KEY, label TEXT NOT NULL, normalized_label TEXT NOT NULL UNIQUE,
    preferred_view TEXT NOT NULL, template TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS source_assignments (
    record_id INTEGER PRIMARY KEY REFERENCES records(id),
    profile_key TEXT REFERENCES source_profiles(key), excluded INTEGER NOT NULL CHECK(excluded IN (0, 1))
);
CREATE TABLE IF NOT EXISTS source_assignment_previews (
    token TEXT PRIMARY KEY, created REAL NOT NULL, plan TEXT NOT NULL, replaces INTEGER NOT NULL
);
"""


def upgrade(db, uri, *, write):
    if db.execute("PRAGMA user_version").fetchone()[0] >= 3:
        return
    if not write:
        with closing(sqlite3.connect(uri + "?mode=rw", uri=True)) as connection:
            upgrade(connection, uri, write=True)
        return
    with db:
        db.execute("BEGIN IMMEDIATE")
        version = db.execute("PRAGMA user_version").fetchone()[0]
        if version == 0:
            for statement in SCHEMA.split(";"):
                if statement.strip():
                    db.execute(statement)
        if version < 2:
            db.execute("ALTER TABLE source_profiles ADD COLUMN strategy TEXT NOT NULL DEFAULT 'editable'")
            db.execute("""CREATE TABLE IF NOT EXISTS source_relations (
                first_id INTEGER NOT NULL REFERENCES records(id),
                second_id INTEGER NOT NULL REFERENCES records(id),
                decision TEXT NOT NULL, preferred_id INTEGER REFERENCES records(id),
                PRIMARY KEY(first_id, second_id)
            )""")
            db.execute("""CREATE TABLE IF NOT EXISTS source_editorial (
                record_id INTEGER PRIMARY KEY REFERENCES records(id),
                eligibility TEXT NOT NULL DEFAULT 'unreviewed',
                eligibility_fingerprint TEXT NOT NULL DEFAULT '',
                revision_date TEXT NOT NULL DEFAULT '',
                date_evidence TEXT NOT NULL DEFAULT '',
                date_fingerprint TEXT NOT NULL DEFAULT ''
            )""")
            db.execute("""CREATE TABLE IF NOT EXISTS source_review_settings (
                name TEXT PRIMARY KEY, value TEXT NOT NULL
            )""")
        if version < 3:
            db.execute("""CREATE TABLE IF NOT EXISTS source_date_history (
                id INTEGER PRIMARY KEY,
                record_id INTEGER NOT NULL REFERENCES records(id),
                revision_date TEXT NOT NULL, date_evidence TEXT NOT NULL, fingerprint TEXT NOT NULL,
                recorded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )""")
            db.execute("PRAGMA user_version = 3")


def normalized_label(label):
    return " ".join(normalize("NFKC", label).casefold().split())


def profiles(db):
    return db.execute("SELECT * FROM source_profiles ORDER BY normalized_label, key").fetchall()


def default_profile(db):
    row = db.execute("SELECT value FROM source_review_settings WHERE name='default-profile'").fetchone()
    return row[0] if row else ""


def save_default_profile(db, key):
    with db:
        if key and not db.execute("SELECT 1 FROM source_profiles WHERE key=?", (key,)).fetchone():
            raise ValueError("Choose a configured default profile.")
        db.execute("INSERT OR REPLACE INTO source_review_settings VALUES ('default-profile', ?)", (key,))


def assignment_options(db):
    return [*((p["key"], p["label"]) for p in profiles(db)),
            (UNASSIGNED, "Unassigned"), (EXCLUDED, "Excluded"), (RESTORE, "Restore from exclusion")]


def save_profile(db, repo, key, label, preferred_view, template, *, create, strategy=None):
    label = " ".join(label.split())
    folded = normalized_label(label)
    if not KEY.fullmatch(key) or key in STATES:
        raise ValueError("Use a stable key of up to 48 lowercase letters, digits, underscores, or hyphens, starting with a letter.")
    if not label or len(label) > 120 or folded in STATES or folded.startswith("@"):
        raise ValueError("Choose a display label of 1 to 120 characters distinct from the review states.")
    if preferred_view not in VIEWS:
        raise ValueError("Choose a preferred source view.")
    definitions = {profile["key"]: profile for profile in profiles(db)}
    if (key in definitions) == create:
        raise ValueError("This key already exists." if create else "Choose an existing profile.")
    previous_template = definitions[key]["template"] if not create else ""
    strategy = strategy or ("editable" if create else definitions[key]["strategy"])
    if strategy not in STRATEGIES:
        raise ValueError("Choose a supported conversion strategy.")
    if template and template not in repo.templates and template != previous_template:
        raise ValueError("Choose an existing collection article template.")
    mode = repo.templates.get(template, {}).get("presentation", "article")
    if strategy in MODES and strategy != mode:
        raise ValueError("Choose a document type that supports the selected conversion strategy.")
    for existing_key, profile in definitions.items():
        if key != existing_key and (folded in (existing_key, profile["normalized_label"])
                                    or key == profile["normalized_label"]):
            raise ValueError("Choose a key and label that are distinct from the other source profiles.")
    with db:
        db.execute("INSERT INTO source_profiles (key, label, normalized_label, preferred_view, template, strategy) "
                   "VALUES (?, ?, ?, ?, ?, ?) "
                   "ON CONFLICT(key) DO UPDATE SET label=excluded.label, normalized_label=excluded.normalized_label, "
                   "preferred_view=excluded.preferred_view, template=excluded.template, strategy=excluded.strategy",
                   (key, label, folded, preferred_view, template, strategy))


def label_for(profile_names, key, excluded):
    label = profile_names.get(key) or "Unassigned"
    return (f"Excluded · {label}" if key else "Excluded") if excluded else label


def next_assignment(current, destination):
    key, excluded = current
    if destination == UNASSIGNED:
        return "", False
    if destination == EXCLUDED:
        return key, True
    if destination == RESTORE:
        return key, False
    return destination, False


def assignment_rows(db):
    return {row["id"]: row for row in db.execute(
        "SELECT r.id, r.fingerprint, r.name, r.title, coalesce(a.profile_key, '') AS profile_key, "
        "coalesce(a.excluded, 0) AS excluded FROM records r LEFT JOIN source_assignments a ON a.record_id=r.id "
        "WHERE r.active=1"
    )}


def plan_assignments(db, targets, *, imported=False):
    definitions = {profile["key"]: profile for profile in profiles(db)}
    records = assignment_rows(db)
    changes = []
    for record_id, target in sorted(targets.items()):
        if target not in definitions and target not in STATES.values():
            raise ValueError("Choose an existing profile or review state.")
        row = records.get(record_id)
        if not row:
            raise ValueError("One of the selected source records is no longer in the active index.")
        before = row["profile_key"], bool(row["excluded"])
        after = next_assignment(before, target)
        if before != after:
            changes.append({"record": record_id, "title": row["title"] or row["name"], "fingerprint": row["fingerprint"],
                            "before": before, "after": after, "replaces": imported and bool(before[0] or before[1])})
    return changes


def preview(db, changes):
    if not changes:
        return ""
    token = uuid4().hex
    now = time()
    with db:
        db.execute("DELETE FROM source_assignment_previews WHERE created < ?", (now - PREVIEW_SECONDS,))
        db.execute("INSERT INTO source_assignment_previews VALUES (?, ?, ?, ?)",
                   (token, now, json.dumps(changes), any(change["replaces"] for change in changes)))
    return token


def apply_preview(db, token, *, acknowledge=False):
    row = db.execute("SELECT * FROM source_assignment_previews WHERE token=?", (token,)).fetchone()
    if not row or time() - row["created"] > PREVIEW_SECONDS:
        raise ValueError("This assignment preview expired or was already applied. Open a fresh preview.")
    if row["replaces"] and not acknowledge:
        raise ValueError("Review the conflicting saved assignments and acknowledge their replacement.")
    changes = json.loads(row["plan"])
    records = assignment_rows(db)
    definitions = {profile["key"] for profile in profiles(db)}
    with db:
        for change in changes:
            current = records.get(change["record"])
            key, excluded = change["after"]
            if (not current or current["fingerprint"] != change["fingerprint"]
                    or [current["profile_key"], bool(current["excluded"])] != change["before"]
                    or (key and key not in definitions)):
                raise ValueError("An affected source or assignment changed after preview. Open a fresh preview.")
            if key or excluded:
                db.execute("INSERT INTO source_assignments VALUES (?, ?, ?) "
                           "ON CONFLICT(record_id) DO UPDATE SET profile_key=excluded.profile_key, excluded=excluded.excluded",
                           (change["record"], key or None, excluded))
            else:
                db.execute("DELETE FROM source_assignments WHERE record_id=?", (change["record"],))
        db.execute("DELETE FROM source_assignment_previews WHERE token=?", (token,))
    return len(changes)


def csv_path(value):
    return os.path.normcase(os.path.normpath(value))


def csv_targets(db, text):
    if not text or len(text.encode("utf-8")) > MAX_CSV:
        raise ValueError("Choose a UTF-8 CSV file of up to 512 KiB.")
    records = assignment_rows(db)
    paths = {}
    for row in db.execute("SELECT original_path, record_id FROM locations WHERE active=1"):
        paths.setdefault(csv_path(row["original_path"]), set()).add(row["record_id"])
    lookup = dict(STATES)
    for profile in profiles(db):
        lookup.update({profile["key"]: profile["key"], profile["normalized_label"]: profile["key"]})
    targets, errors = {}, []
    try:
        reader = csv.DictReader(StringIO(text.lstrip("\ufeff"), newline=""), strict=True)
        fields = reader.fieldnames or []
        if (len(set(fields)) != len(fields) or not {"profile"} <= set(fields)
                or not ({"record_id", "original_path"} & set(fields))
                or set(fields) - {"record_id", "original_path", "profile"}):
            raise ValueError("Use a profile column and at least one of record_id or original_path.")
        for count, row in enumerate(reader, 1):
            if count > MAX_ROWS:
                raise ValueError(f"Use at most {MAX_ROWS} CSV rows.")
            line = reader.line_num
            if None in row or any(value is None for value in row.values()):
                errors.append(f"Line {line}: columns do not match the header.")
                continue
            record_id = row.get("record_id", "").strip()
            path = row.get("original_path", "")
            chosen = row["profile"].strip()
            target = lookup.get(normalized_label(chosen))
            if target is None:
                errors.append(f"Line {line}: unknown profile label or key {chosen!r}.")
            if bool(record_id) == bool(path):
                errors.append(f"Line {line}: supply either a record ID or an original path.")
                continue
            if record_id:
                match = int(record_id) if len(record_id) <= 19 and record_id.isascii() and record_id.isdecimal() else None
                matches = {match} if match in records else set()
            else:
                matches = paths.get(csv_path(path), set())
            if len(matches) != 1:
                message = "no active source matches" if not matches else "the original path matches multiple records"
                errors.append(f"Line {line}: {message}.")
                continue
            if target is not None:
                match, = matches
                earlier = targets.setdefault(match, target)
                if earlier != target:
                    errors.append(f"Line {line}: conflicting assignments for source #{match}.")
    except csv.Error as error:
        raise ValueError("Could not read the CSV. Check the quoting and column count.") from error
    if not targets and not errors:
        raise ValueError("Add at least one assignment row to the CSV.")
    return targets, errors
