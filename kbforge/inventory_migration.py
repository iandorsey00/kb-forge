"""Persist inventory conversions, review decisions and import receipts on the host."""

import argparse
from contextlib import contextmanager, nullcontext
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import sqlite3
import sys
from tempfile import TemporaryDirectory

from .document_batches import BUSY, DocumentBatch, convert_document, write_document_proposal
from .docx import DOCX_LAYOUT_NOTE, ConversionCancelled, converter_path
from .importing import (MAX_MARKDOWN, Source, asset_fingerprints, digest, inspect_import, install_import, load_sources,
                        portable_markdown, recover_import_confirmation, tree_fingerprint)
from .local_settings import local_process_lock, native_io_path, user_config_directory
from .pdf_import import OCR_LANGUAGES, PDF_TEXT_NOTE
from .repository import Repository, article_source
from .source_inventory import SourceUnavailable, plan_inventory, read_source

LAYOUT_NOTES = {DOCX_LAYOUT_NOTE, PDF_TEXT_NOTE}

SCHEMA = """
CREATE TABLE IF NOT EXISTS job (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    collection TEXT NOT NULL, inventory TEXT NOT NULL,
    owner TEXT NOT NULL, language TEXT NOT NULL, document_type TEXT NOT NULL,
    ocr_language TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS entries (
    id INTEGER PRIMARY KEY,
    representative INTEGER REFERENCES paths(id),
    conversion TEXT NOT NULL,
    decision TEXT NOT NULL DEFAULT 'pending',
    message TEXT NOT NULL DEFAULT '',
    warnings TEXT NOT NULL DEFAULT '[]',
    proposal_hash TEXT, reviewed_markdown BLOB, approval TEXT,
    separate INTEGER NOT NULL DEFAULT 0,
    article_id TEXT, language TEXT
);
CREATE TABLE IF NOT EXISTS paths (
    id INTEGER PRIMARY KEY, entry_id INTEGER NOT NULL REFERENCES entries(id),
    file_id INTEGER NOT NULL, source_root TEXT NOT NULL,
    relative_path TEXT NOT NULL, original_path TEXT NOT NULL, location TEXT NOT NULL,
    extension TEXT NOT NULL, size_bytes INTEGER NOT NULL, scan_status TEXT NOT NULL,
    eligibility TEXT NOT NULL, issue TEXT NOT NULL, modified_ns INTEGER, sha256 TEXT NOT NULL,
    current_status TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS paths_entry ON paths(entry_id);
CREATE VIEW IF NOT EXISTS migration_results AS
    SELECT p.file_id, p.original_path, p.source_root, p.relative_path, p.location,
           p.extension, p.size_bytes, p.scan_status, p.eligibility, p.issue, p.current_status,
           p.modified_ns, p.sha256, p.entry_id,
           (p.id = e.representative) AS representative,
           e.conversion, e.decision, e.message, e.article_id, e.language
    FROM paths p JOIN entries e ON p.entry_id = e.id;
"""


class Migration:
    def __init__(self, repo, directory, db):
        self.repo, self.directory, self.db = repo, directory, db
        self.job = db.execute("SELECT * FROM job WHERE id = 1").fetchone()
        if self.job and self.job["collection"] != os.path.normcase(str(repo.root)):
            raise ValueError("This inventory migration belongs to a different collection.")

    def plan(self, inventory, *, owner, language, document_type):
        if self.job:
            raise ValueError("This job has already been planned. Use status or continue the existing job.")
        language = language or self.repo.config["languages"][0]
        if language not in self.repo.config["languages"]:
            raise ValueError("Choose a language configured in the collection.")
        if document_type and document_type not in self.repo.templates:
            raise ValueError("Choose a document type configured in the collection.")
        if not owner.strip():
            raise ValueError("Set a nonempty owner for the drafts.")
        groups = plan_inventory(inventory)
        with self.db:
            self.db.execute("INSERT INTO job(id, collection, inventory, owner, language, document_type) "
                            "VALUES (1, ?, ?, ?, ?, ?)",
                            (os.path.normcase(str(self.repo.root)), str(inventory.resolve()),
                             owner.strip(), language, document_type))
            for members in groups.values():
                entry_id = self.db.execute("INSERT INTO entries(conversion) VALUES ('blocked')").lastrowid
                for member in members:
                    path_id = self.db.execute(
                        """INSERT INTO paths(entry_id, file_id, source_root, relative_path, original_path, location,
                                          extension, size_bytes, scan_status, eligibility, issue, modified_ns, sha256)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                        (entry_id, *member),
                    ).lastrowid
                    if member[8] == "eligible":
                        self.db.execute("UPDATE entries SET representative = ?, conversion = 'queued' "
                                        "WHERE id = ? AND representative IS NULL", (path_id, entry_id))
        self.job = self.db.execute("SELECT * FROM job WHERE id = 1").fetchone()

    def entry(self, entry_id):
        row = self.db.execute("SELECT * FROM entries WHERE id = ?", (entry_id,)).fetchone()
        if row is None:
            raise ValueError("Choose an entry listed by status.")
        return row

    def paths(self, entry_id, *, eligible=False):
        query = "SELECT * FROM paths WHERE entry_id = ?"
        if eligible:
            query += " AND eligibility = 'eligible'"
        return self.db.execute(query + " ORDER BY id", (entry_id,)).fetchall()

    def folder(self, entry_id):
        return self.directory / f"entry-{entry_id}"

    def receipt(self, entry_id):
        return self.folder(entry_id) / "confirmation.json"

    def update(self, entry_id, **changes):
        # Keys are internal column names, and every value is bound as data.
        assignments = ", ".join(f"{key} = ?" for key in changes)
        with self.db:
            self.db.execute(f"UPDATE entries SET {assignments} WHERE id = ?", (*changes.values(), entry_id))

    def status(self, output):
        counts = dict(self.db.execute("SELECT conversion, COUNT(*) FROM entries GROUP BY conversion"))
        print(f"{self.db.execute('SELECT COUNT(*) FROM paths').fetchone()[0]} original paths · "
              f"{sum(counts.values())} queue entries", file=output)
        print(" · ".join(f"{count} {state}" for state, count in counts.items()), file=output)
        for state, count in self.db.execute("SELECT eligibility, COUNT(*) FROM paths GROUP BY eligibility"):
            print(f"{count} source paths: {state}", file=output)
        for row in self.db.execute(
            "SELECT id, conversion, decision, article_id, message, "
            "COALESCE((SELECT original_path FROM paths WHERE id = entries.representative), "
            "(SELECT original_path FROM paths WHERE entry_id = entries.id ORDER BY id LIMIT 1)) AS source "
            "FROM entries ORDER BY id"
        ):
            print(f"{row['id']}  {row['conversion']} / {row['decision']}  "
                  f"{row['source'] or ''}  {row['article_id'] or ''}  {row['message']}", file=output)
        for row in self.db.execute("SELECT entry_id, original_path, eligibility, issue, current_status FROM paths "
                                   "WHERE eligibility != 'eligible' OR current_status != '' ORDER BY entry_id, id"):
            print(f"{row['entry_id']}  {row['current_status'] or row['eligibility']}  "
                  f"{row['original_path']}  {row['issue']}", file=output)

    def mappings(self):
        return [dict(row) for row in self.db.execute("SELECT * FROM migration_results ORDER BY entry_id, source_root, relative_path")]

    def read_path(self, row):
        try:
            data, _ = read_source(Path(row["location"]), row["size_bytes"],
                                  expected_time=row["modified_ns"], expected_hash=row["sha256"])
        except SourceUnavailable as error:
            with self.db:
                self.db.execute("UPDATE paths SET current_status = ? WHERE id = ?", (error.status, row["id"]))
            raise ValueError(f"{row['location']}: {error}") from error
        if row["current_status"]:
            with self.db:
                self.db.execute("UPDATE paths SET current_status = '' WHERE id = ?", (row["id"],))
        return data

    def convert(self, *, ocr_language=None, retry=None, output):
        if retry is not None and self.entry(retry)["conversion"] not in ("failed", "running"):
            raise ValueError("Choose a failed or interrupted conversion to retry.")
        # Use the same host-local conversion lease as the interactive document importer.
        profile = DocumentBatch(self.repo.root).profile
        profile.mkdir(parents=True, exist_ok=True, mode=0o700)
        with local_process_lock(profile / "conversion.lock", BUSY):
            with self.db:
                if ocr_language is None:
                    ocr_language = self.job["ocr_language"]
                else:
                    self.db.execute("UPDATE job SET ocr_language = ? WHERE id = 1", (ocr_language,))
                self.db.execute("UPDATE entries SET conversion = 'queued' WHERE conversion = 'running'")
                if retry is not None:
                    self.db.execute("UPDATE entries SET conversion = 'queued' WHERE id = ?", (retry,))
            pending = self.db.execute(
                "SELECT * FROM entries WHERE conversion = 'queued' AND (? IS NULL OR id = ?) ORDER BY id",
                (retry, retry),
            ).fetchall()
            program = converter_path()
            for entry in pending:
                entry_id = entry["id"]
                row = self.db.execute("SELECT * FROM paths WHERE id = ?", (entry["representative"],)).fetchone()
                folder = self.folder(entry_id)
                folder.mkdir(exist_ok=True)
                self.update(entry_id, conversion="running", message="")
                try:
                    # Replace the scratch input if a previous process was interrupted.
                    snapshot = folder / ("input" + row["extension"])
                    try:
                        data = self.read_path(row)
                        if row["extension"] == ".pdf" and b"%PDF-" not in data[:1024]:
                            raise ValueError("The selected file does not have a PDF header.")
                        snapshot.write_bytes(data)
                        proposal, warnings, table_review, pdf_loss = convert_document(
                            snapshot, Path(row["location"]).name, program=program, cancelled=lambda: False,
                            ocr_language=ocr_language,
                        )
                    finally:
                        snapshot.unlink(missing_ok=True)
                    staged = folder / "proposal"
                    if staged.exists():
                        shutil.rmtree(staged)
                    write_document_proposal(staged, proposal)
                    # Apply the usual bounded package reader before making this available for review.
                    load_sources(staged)
                    self.update(entry_id, conversion="ready", warnings=json.dumps([warnings, table_review, pdf_loss]),
                                proposal_hash=tree_fingerprint(staged))
                    print(f"{entry_id}: ready", file=output, flush=True)
                except (ValueError, OSError, ConversionCancelled) as error:
                    self.update(entry_id, conversion="failed", message=str(error) or "Conversion interrupted.")
                    print(f"{entry_id}: {error}", file=output, flush=True)
        print(f"Processed {len(pending)} queued entries.", file=output)

    def source(self, entry):
        if entry["conversion"] != "ready":
            raise ValueError("Choose a completed conversion to review.")
        staged = self.folder(entry["id"]) / "proposal"
        if tree_fingerprint(staged) != entry["proposal_hash"]:
            raise ValueError("The staged conversion changed outside KB Forge.")
        package, = load_sources(staged).values()
        name, = package.editions
        data = entry["reviewed_markdown"] or package.editions[name]
        metadata, body = portable_markdown(data)
        metadata.setdefault("owner", self.job["owner"])
        metadata.setdefault("language", self.job["language"])
        if self.job["document_type"]:
            metadata.setdefault("type", self.job["document_type"])
        if not body.strip():
            raise ValueError("A migration draft needs Markdown content.")
        original = self.db.execute("SELECT extension, sha256 FROM paths WHERE id = ?",
                                   (entry["representative"],)).fetchone()
        origin = original["extension"][1:] + ":" + original["sha256"]
        edition = article_source(metadata, body, raw_body=True).encode("utf-8")
        return Source({name: edition}, package.assets, origin)

    def preview(self, entry):
        source = self.source(entry)
        with TemporaryDirectory(prefix=".preview-", dir=self.folder(entry["id"])) as directory:
            plan = inspect_import(self.repo, source, Path(directory))
        warnings, table_review, pdf_loss = json.loads(entry["warnings"])
        reasons = [warning for warning in warnings if warning not in LAYOUT_NOTES]
        if table_review:
            reasons.append("Compare the converted table with the Word document.")
        if pdf_loss:
            reasons.append("Check the missing or uncertain content in the PDF conversion.")
        if any(row["eligibility"] != "eligible" for row in self.paths(entry["id"])):
            reasons.append("Review the unavailable or ineligible locations represented by this source.")
        for level, _, message in plan.findings:
            if level == "Warning" and message != "Set a review date.":
                reasons.append(message)
        findings = [(level, path.removeprefix(f"articles/{plan.article_id}/"), message)
                    for level, path, message in plan.findings]
        # Keep the approval stable as the next available ID and import date advance.
        editions = {lang: ({key: value for key, value in metadata.items() if key not in {"id", "updated_on"}}, body)
                    for lang, (metadata, body) in plan.editions.items()}
        approval = digest([sha256(self.repo.path("kbforge.yaml").read_bytes()).hexdigest(), editions, findings,
                           sorted(plan.duplicates), reasons, entry["proposal_hash"],
                           asset_fingerprints(source.assets), source.origin])
        return source, plan, reasons, approval

    def editable(self, entry_id):
        entry = self.entry(entry_id)
        if entry["article_id"] or self.receipt(entry_id).exists():
            raise ValueError("This draft has been applied or needs apply recovery before further review.")
        return entry

    def review(self, entry_id, *, markdown=None, destination=None, output):
        entry = self.entry(entry_id)
        if markdown:
            entry = self.editable(entry_id)
            if entry["conversion"] != "ready":
                raise ValueError("Choose a completed conversion to review.")
            with markdown.open("rb") as stream:
                data = stream.read(MAX_MARKDOWN + 1)
            portable_markdown(data)
            self.update(entry_id, reviewed_markdown=data, decision="pending", approval=None, separate=0, message="")
            entry = self.entry(entry_id)
        print(f"{entry_id}: {entry['conversion']} / {entry['decision']}", file=output)
        for path in self.paths(entry_id):
            state = path["current_status"] or path["eligibility"]
            issue = f" — {path['issue']}" if path["issue"] else ""
            print(f"{path['original_path']} ({state}){issue}", file=output)
        if entry["message"]:
            print(entry["message"], file=output)
        if entry["conversion"] != "ready":
            if destination:
                raise ValueError("This entry has no converted Markdown to export.")
            return
        source, plan, reasons, _ = self.preview(entry)
        for warning in json.loads(entry["warnings"])[0]:
            if warning in LAYOUT_NOTES:
                print(warning, file=output)
        for reason in reasons:
            print(f"Review: {reason}", file=output)
        for level, path, finding in plan.findings:
            print(f"{level} {path}: {finding}", file=output)
        for article_id, matches in plan.duplicates:
            print(f"Possible match {article_id}: {', '.join(matches)}", file=output)
        if reasons:
            print("Individual review required.", file=output)
        data, = source.editions.values()
        if destination:
            if destination.resolve().is_relative_to(self.repo.root):
                raise ValueError("Save review copies outside the collection.")
            with destination.open("xb") as stream:
                stream.write(data)
        else:
            print(data.decode("utf-8"), file=output)

    def approve(self, entry_id, *, clean=False, acknowledge=False, separate=False, output):
        if clean:
            rows = self.db.execute("SELECT * FROM entries WHERE conversion = 'ready' AND decision = 'pending' "
                                   "AND article_id IS NULL ORDER BY id").fetchall()
        else:
            rows = [self.editable(entry_id)]
        approved = 0
        for entry in rows:
            try:
                self.editable(entry["id"])
                _, plan, reasons, signature = self.preview(entry)
                errors = [message for level, _, message in plan.findings if level == "Error"]
                if errors:
                    raise ValueError("Resolve validation errors: " + "; ".join(errors))
                if plan.duplicates and not separate:
                    raise ValueError("Review the possible matches and use --separate to approve a distinct draft.")
                if reasons and not acknowledge:
                    raise ValueError("Review warnings and use --acknowledge-warnings after checking the originals.")
            except ValueError as error:
                if not clean:
                    raise
                print(f"{entry['id']}: needs review ({error})", file=output)
                continue
            self.update(entry["id"], decision="approved", approval=signature, separate=int(separate), message="")
            approved += 1
        print(f"Approved {approved} drafts.", file=output)

    def skip(self, entry_id):
        self.editable(entry_id)
        self.update(entry_id, decision="skipped", approval=None, separate=0, message="")

    def recover(self, output):
        count = 0
        for row in self.db.execute("SELECT id FROM entries WHERE article_id IS NULL").fetchall():
            entry_id = row["id"]
            receipt = self.receipt(entry_id)
            if receipt.exists():
                result = recover_import_confirmation(self.repo, receipt)
                if result.get("status") == "committed":
                    self.update(entry_id, article_id=result["article_id"], language=result["language"], message="")
                    print(f"{entry_id}: recovered {result['article_id']} ({result['language']})", file=output)
                    count += 1
        return count

    def verify_approval(self, entry):
        for path in self.paths(entry["id"], eligible=True):
            self.read_path(path)
        source, plan, _, signature = self.preview(entry)
        if signature != entry["approval"] or not plan.permitted(separate=bool(entry["separate"])):
            raise ValueError("The proposal or collection changed after approval. Review and approve it again.")
        return source, plan

    def apply(self, output):
        recovered = self.recover(output)
        entries = self.db.execute("SELECT * FROM entries WHERE decision = 'approved' AND article_id IS NULL "
                                  "ORDER BY id").fetchall()
        issues = []
        for entry in entries:
            try:
                self.verify_approval(entry)
            except ValueError as error:
                self.update(entry["id"], message=str(error))
                issues.append(f"{entry['id']}: {error}")
        if issues:
            raise ValueError("Approved drafts were blocked before apply:\n" + "\n".join(issues))
        installed = 0
        for entry in entries:
            try:
                # Earlier drafts in this set may introduce new duplicate findings.
                source, preview = self.verify_approval(entry)
                result = install_import(self.repo, source, expected=preview.signature, separate=bool(entry["separate"]),
                                        confirmation=self.receipt(entry["id"]))
            except ValueError as error:
                self.update(entry["id"], message=str(error))
                raise ValueError(f"Entry {entry['id']} stopped apply after {installed} drafts. {error}") from error
            self.update(entry["id"], article_id=result.article_id, language=next(iter(result.editions)), message="")
            installed += 1
            print(f"{entry['id']}: applied {result.article_id}", file=output, flush=True)
        print(f"Applied {installed} drafts and recovered {recovered} prior drafts.", file=output)


@contextmanager
def open_migration(repo, directory, action):
    if directory.resolve().is_relative_to(repo.root):
        raise ValueError("Keep the private migration job outside the collection.")
    if action == "plan":
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    database = directory / "job.sqlite"
    if action != "plan" and not database.is_file():
        raise ValueError("Plan the inventory before opening or running the job.")
    read_only = action in {"status", "mappings"}
    lease = (nullcontext() if read_only else local_process_lock(
        native_io_path(directory / "job.lock"), "Another migration command is active."
    ))
    with lease:
        uri = directory.resolve().joinpath("job.sqlite").as_uri()
        mode = "rwc" if action == "plan" else "ro" if read_only else "rw"
        db = sqlite3.connect(uri + "?mode=" + mode, uri=True)
        try:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys = ON")
            if action == "plan":
                db.executescript(SCHEMA)
            migration = Migration(repo, native_io_path(directory), db)
            if action != "plan" and not migration.job:
                raise ValueError("Plan the inventory before opening or running the job.")
            yield migration
        finally:
            db.close()


def main(argv, *, output=None, errors=None):
    output = sys.stdout if output is None else output
    errors = sys.stderr if errors is None else errors
    parser = argparse.ArgumentParser(prog="python -m kbforge inventory-migration",
                                     description="Convert a local source inventory into reviewed article drafts.")
    parser.add_argument("collection", type=Path)
    parser.add_argument("--job", type=Path, help="Private job directory outside the collection")
    actions = parser.add_subparsers(dest="action", required=True)
    plan = actions.add_parser("plan", help="Read the SQLite inventory and plan eligible documents")
    plan.add_argument("--inventory", type=Path, help="Path to SourceInventory.sqlite")
    plan.add_argument("--owner", required=True, help="Default draft owner")
    plan.add_argument("--language", default="", help="Default language edition")
    plan.add_argument("--type", default="", help="Default collection document type")
    actions.add_parser("status", help="List queue entries and their status")
    convert = actions.add_parser("convert", help="Convert remaining eligible documents")
    convert.add_argument("--ocr-language", choices=("off", *(language for language in OCR_LANGUAGES if language)),
                         help="Save the PDF OCR setting for this job")
    convert.add_argument("--retry", type=int, metavar="ENTRY", help="Retry a single failed or interrupted conversion")
    review = actions.add_parser("review", help="Inspect a conversion and its import findings")
    review.add_argument("entry", type=int)
    review.add_argument("--output", type=Path, help="Save the Markdown preview to a new file")
    review.add_argument("--markdown", type=Path, help="Save corrected Markdown before previewing")
    approve = actions.add_parser("approve", help="Approve a reviewed entry or the set with no unresolved findings")
    approve.add_argument("entry", nargs="?", type=int)
    approve.add_argument("--clean", action="store_true")
    approve.add_argument("--acknowledge-warnings", action="store_true")
    approve.add_argument("--separate", action="store_true", help="Create a distinct draft despite possible matches")
    actions.add_parser("skip", help="Exclude an entry from apply").add_argument("entry", type=int)
    actions.add_parser("apply", help="Validate and create the approved drafts")
    actions.add_parser("mappings", help="Print original paths and results as JSON")
    args = parser.parse_args(argv)
    if args.action == "approve":
        if (args.entry is not None) == args.clean:
            approve.error("Choose either an entry or --clean.")
        if args.clean and (args.acknowledge_warnings or args.separate):
            approve.error("Warnings and possible matches require approval of an individual entry.")
    try:
        repo = Repository(args.collection.expanduser())
        key = sha256(os.fsencode(os.path.normcase(str(repo.root)))).hexdigest()
        directory = (args.job or user_config_directory() / "inventory-migrations" / key).expanduser().resolve()
        with open_migration(repo, directory, args.action) as job:
            if args.action == "plan":
                inventory = args.inventory or user_config_directory() / "SourceInventory.sqlite"
                job.plan(inventory.expanduser(), owner=args.owner, language=args.language, document_type=args.type)
                print(f"Job directory: {directory}", file=output)
                job.status(output)
            elif args.action == "status":
                job.status(output)
            elif args.action == "convert":
                ocr_language = "" if args.ocr_language == "off" else args.ocr_language
                job.convert(ocr_language=ocr_language, retry=args.retry, output=output)
            elif args.action == "review":
                job.review(args.entry, markdown=args.markdown, destination=args.output, output=output)
            elif args.action == "approve":
                job.approve(args.entry, clean=args.clean, acknowledge=args.acknowledge_warnings,
                            separate=args.separate, output=output)
            elif args.action == "skip":
                job.skip(args.entry)
            elif args.action == "apply":
                job.apply(output)
            elif args.action == "mappings":
                print(json.dumps(job.mappings(), indent=2), file=output)
    except (OSError, ValueError, sqlite3.Error) as error:
        print(f"KB Forge: {error}", file=errors)
        return 1
    except KeyboardInterrupt:
        print("KB Forge: Interrupted. Run the command again to resume from saved progress.", file=errors)
        return 130
    return 0
