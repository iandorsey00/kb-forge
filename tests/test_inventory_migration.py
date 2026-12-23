"""Exercise the local inventory command with fictional documents and collections."""

from collections import Counter
from contextlib import closing, redirect_stderr, redirect_stdout
from hashlib import sha256
from io import StringIO
import json
from os import utime
from pathlib import Path
import sqlite3
from subprocess import run
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from kbforge.app import main
from kbforge.importing import MAX_SOURCE, Source, install_import
from kbforge.pdf import pdf_available
from kbforge.repository import Repository, article_source, initialize_collection, load_article, save_article
from test_docx_import import PANDOC
from test_pdf_import import PDF_TOOLS, fictional_pdf

INVENTORY = """
CREATE TABLE roots (root_id INTEGER PRIMARY KEY, path TEXT);
CREATE TABLE files (file_id INTEGER PRIMARY KEY, original_path TEXT, extension TEXT, size_bytes INTEGER, modified_ns INTEGER);
CREATE TABLE locations (root_id INTEGER, file_id INTEGER, relative_path TEXT, last_seen_scan_id INTEGER);
CREATE TABLE scans (scan_id INTEGER, root_id INTEGER, status TEXT);
CREATE TABLE duplicate_candidates (file_id INTEGER, original_path TEXT, extension TEXT, size_bytes INTEGER);
CREATE TABLE duplicate_check_results (file_id INTEGER, run_id INTEGER, sha256 TEXT, size_bytes INTEGER, modified_ns INTEGER);
CREATE TABLE duplicate_check_runs (run_id INTEGER);
CREATE VIEW inventory AS
    SELECT f.file_id, r.path AS source_root, l.relative_path, f.original_path,
           f.extension, f.size_bytes,
           strftime('%Y-%m-%dT%H:%M:%fZ', f.modified_ns / 1e9, 'unixepoch') AS modified_utc,
           CASE WHEN l.last_seen_scan_id = s.scan_id THEN 'present'
                WHEN s.status = 'complete' THEN 'missing'
                ELSE 'unverified' END AS status
    FROM locations AS l
    JOIN roots AS r ON r.root_id = l.root_id
    JOIN files AS f ON f.file_id = l.file_id
    JOIN scans AS s ON s.scan_id = (SELECT max(scan_id) FROM scans WHERE root_id = l.root_id);
CREATE VIEW verified_duplicates AS
    WITH verified AS (
        SELECT c.file_id, c.original_path, c.extension, c.size_bytes, r.sha256
        FROM duplicate_candidates AS c
        JOIN files AS f USING (file_id)
        JOIN duplicate_check_results AS r USING (file_id)
        WHERE r.run_id = (SELECT max(run_id) FROM duplicate_check_runs)
          AND r.sha256 IS NOT NULL
          AND r.size_bytes = c.size_bytes AND r.modified_ns = f.modified_ns
    ), groups AS (
        SELECT size_bytes, sha256, count(*) AS copies
        FROM verified GROUP BY size_bytes, sha256 HAVING count(*) > 1
    )
    SELECT v.*, g.copies FROM verified AS v JOIN groups AS g USING (size_bytes, sha256);
"""


class InventoryMigrationTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.collection = self.root / "collection"
        self.inventory = self.root / "SourceInventory.sqlite"
        self.job = self.root / "job"
        self.roots = [self.root / name for name in ("Fictional Catalog", "Fictional Sharing")]
        initialize_collection(self.collection, "Fictional Inventory", "DOC", 4, "en-US")
        self.db = sqlite3.connect(self.inventory)
        self.addCleanup(self.db.close)
        self.db.executescript(INVENTORY)
        for root_id, root in enumerate(self.roots, 1):
            root.mkdir()
            self.db.execute("INSERT INTO roots VALUES (?, ?)", (root_id, str(root)))
            self.db.execute("INSERT INTO scans VALUES (?, ?, 'complete')", (root_id, root_id))
        self.db.execute("INSERT INTO duplicate_check_runs VALUES (1)")
        self.next_id = 1
        self.enterContext(patch("kbforge.document_batches.user_config_directory", return_value=self.root / "profile"))

    def record(self, path, *, duplicate=None, seen=True):
        root_id = self.roots.index(path.parent) + 1
        state = path.stat()
        file_id = self.next_id
        self.next_id += 1
        file = (file_id, str(path), path.suffix, state.st_size)
        with self.db:
            self.db.execute("INSERT INTO files VALUES (?, ?, ?, ?, ?)", (*file, state.st_mtime_ns))
            self.db.execute("INSERT INTO locations VALUES (?, ?, ?, ?)",
                            (root_id, file_id, path.name, root_id if seen else 0))
            if duplicate:
                self.db.execute("INSERT INTO duplicate_candidates VALUES (?, ?, ?, ?)", file)
                self.db.execute("INSERT INTO duplicate_check_results VALUES (?, 1, ?, ?, ?)",
                                (file_id, sha256(duplicate).hexdigest(), state.st_size, state.st_mtime_ns))
        return path

    def source(self, name, data, *, root=0, duplicate=None, seen=True):
        path = self.roots[root] / name
        path.write_bytes(data)
        return self.record(path, duplicate=duplicate, seen=seen)

    def command(self, *args, code=0):
        with redirect_stdout(StringIO()) as output, redirect_stderr(StringIO()) as errors:
            result = main(["inventory-migration", str(self.collection), "--job", str(self.job), *map(str, args)])
        self.assertEqual(result, code, output.getvalue() + errors.getvalue())
        return output.getvalue() + errors.getvalue()

    def plan(self):
        return self.command("plan", "--inventory", self.inventory, "--owner", "Fictional team", "--type", "article")

    def mappings(self):
        return json.loads(self.command("mappings"))

    @staticmethod
    def proposal(title, body):
        return Source({"source.md": article_source({"title": title}, body).encode()}, {})

    def fixture_conversion(self, snapshot, filename, *, program, cancelled, ocr_language):
        index = int(Path(filename).stem[1:], 16)
        if index == 221:
            raise ValueError("Synthetic conversion failed")
        warnings = ["Local OCR produced approximate text on page 1."] if index == 225 else []
        return self.proposal(f"D{index:03x}", f"Synthetic body {index}."), warnings, "", bool(warnings)

    def test_full_inventory_resumes_conversion_and_apply(self):
        sources = []
        for index in range(229):
            suffix = ".pdf" if index in (221, 225) or index % 4 == 0 else ".docx"
            if index == 220:
                suffix = ".docm"
            data = f"%PDF-1.4 synthetic {index}".encode()
            name = f"D{index:03x}{suffix}"
            if index == 224:
                path = self.roots[0] / name
                with path.open("wb") as file:
                    file.truncate(MAX_SOURCE + 1)
                sources.append(self.record(path))
            else:
                sources.append(self.source(name, data, duplicate=data if index < 65 else None))
            if index < 65:
                self.source(name, data, root=1, duplicate=data)
                if index < 2:
                    self.source(f"Alias-{index}{suffix}", data, root=1, duplicate=data)
        sources[223].unlink()
        before = self.inventory.read_bytes()
        status = self.plan()
        self.assertEqual(self.inventory.read_bytes(), before)
        self.assertIn("296 original paths · 229 queue entries", status)
        self.assertIn("1 source paths: unsupported", status)
        self.assertIn("1 source paths: missing", status)
        self.assertIn("1 source paths: size_limit", status)
        sources[222].write_bytes(b"Saved after planning")
        calls = Counter()

        def convert(snapshot, filename, **options):
            calls[filename] += 1
            self.assertEqual(options["ocr_language"], "chi_sim")
            if filename == sources[1].name and calls[filename] == 1:
                raise KeyboardInterrupt
            return self.fixture_conversion(snapshot, filename, **options)

        with patch("kbforge.inventory_migration.convert_document", side_effect=convert):
            self.command("convert", "--ocr-language", "chi_sim", code=130)
            self.assertIn("running / pending", self.command("status"))
            self.command("convert")
            self.command("convert")
            self.assertEqual(calls[sources[0].name], 1)
            self.assertEqual(calls[sources[1].name], 2)
            self.assertEqual(calls[sources[221].name], 1)
            self.assertNotIn(sources[222].name, calls)
            mapping = {row["location"]: row for row in self.mappings()}
            self.assertEqual(mapping[str(sources[222])]["current_status"], "changed")
            failed = mapping[str(sources[221])]
            self.assertEqual(failed["conversion"], "failed")
            self.assertIn("Synthetic conversion failed", failed["message"])
            self.assertIn("Synthetic conversion failed", self.command("review", failed["entry_id"]))
            unsupported = mapping[str(sources[220])]
            self.assertIn("Review this format manually", self.command("review", unsupported["entry_id"]))
            self.command("convert", "--retry", failed["entry_id"])
            self.assertEqual(calls[sources[221].name], 2)

        ocr_entry = mapping[str(sources[225])]["entry_id"]
        with patch("kbforge.repository.pandoc", return_value='{"blocks": []}'):
            self.assertIn("Approved 223 drafts.", self.command("approve", "--clean"))
            self.assertIn("approximate text", self.command("review", ocr_entry))
            self.assertIn("--acknowledge-warnings", self.command("approve", ocr_entry, code=1))
            self.command("approve", ocr_entry, "--acknowledge-warnings")

            def interrupt_after_install(*args, **kwargs):
                install_import(*args, **kwargs)
                raise KeyboardInterrupt

            with patch("kbforge.inventory_migration.install_import", side_effect=interrupt_after_install):
                self.command("apply", code=130)
            self.assertEqual(len(list(Repository(self.collection).scan())), 1)
            self.assertFalse(any(row["article_id"] for row in self.mappings()))
            self.assertIn("Applied 223 drafts and recovered 1 prior drafts.", self.command("apply"))
            self.assertIn("Applied 0 drafts and recovered 0 prior drafts.", self.command("apply"))

        editions = list(Repository(self.collection).scan())
        self.assertEqual(len(editions), 224)
        self.assertTrue(all(metadata["status"] == "draft" for _, metadata, _, _ in editions))
        with closing(sqlite3.connect(self.job / "job.sqlite")) as db:
            counts = db.execute("SELECT count(*), count(article_id), count(DISTINCT article_id) FROM migration_results")
            self.assertEqual(counts.fetchone(), (296, 291, 224))
            groups = db.execute("SELECT article_id, count(*) FROM migration_results WHERE article_id IS NOT NULL "
                                "GROUP BY article_id HAVING count(*) > 1")
            self.assertEqual(Counter(count for _, count in groups), {2: 63, 3: 2})
            self.assertEqual(db.execute("SELECT DISTINCT language FROM migration_results WHERE article_id IS NOT NULL")
                             .fetchall(), [("en-US",)])

    def test_apply_rechecks_source_and_collection_before_creating_drafts(self):
        for index in range(4):
            self.source(f"D{index:03x}.docx", f"Fictional source {index}.".encode())
        self.plan()
        with (patch("kbforge.inventory_migration.convert_document", side_effect=self.fixture_conversion),
              patch("kbforge.repository.pandoc", return_value='{"blocks": []}')):
            self.command("convert")
            self.command("approve", "--clean")
            repo = Repository(self.collection)
            origin = self.roots[0] / "D001.docx"
            before = origin.stat()
            # Keep both size and original mtime but change the bytes.
            original = origin.read_bytes()
            origin.write_bytes(b"X" + original[1:])
            utime(origin, ns=(before.st_atime_ns, before.st_mtime_ns))
            result = self.command("apply", code=1)
            self.assertIn("blocked before apply", result)
            self.assertIn("source bytes changed", result)
            self.assertEqual(list(repo.scan()), [])
            self.command("skip", 2)

            # Create an article that causes a new possible match after approval.
            repo.path("articles", "DOC-0042").mkdir()
            save_article(repo.path("articles", "DOC-0042", "en-US.md"),
                         {"id": "DOC-0042", "title": "D002", "language": "en-US", "status": "draft",
                          "type": "article", "owner": "Fictional team", "revision": 1}, "Previously saved body.")
            self.assertIn("changed after approval", self.command("apply", code=1))
            self.assertEqual(len(list(repo.scan())), 1)

            preview = self.root / "edited.md"
            self.assertIn("Possible match DOC-0042", self.command("review", 3, "--output", preview))
            self.assertIn("--separate", self.command("approve", 3, code=1))
            preview.write_text(preview.read_text(encoding="utf-8").replace('"D002"', '"Edited title"'),
                               encoding="utf-8")
            self.command("review", 3, "--markdown", preview)
            self.command("approve", 3)
            self.command("apply")
        applied = [row for row in self.mappings() if row["article_id"]]
        self.assertEqual(len(applied), 3)
        self.assertIn("Edited title", [metadata["title"] for _, metadata, _, _ in repo.scan()])

    @unittest.skipUnless(PANDOC and PDF_TOOLS and pdf_available(), "Pandoc and PDF tools required")
    def test_real_word_and_text_pdf(self):
        word = self.roots[0] / "Switch.docx"
        run([PANDOC, "-f", "markdown", "-t", "docx", "-o", str(word)],
            input=b"---\ntitle: Switch settings\n---\n\nSet dial to the marked position.\n", check=True, timeout=15)
        self.record(word)
        self.source("Relay.pdf", fictional_pdf(text_pages=(("Inspect the fictional relay.", "The green indicator is on."),)))
        self.plan()
        self.assertIn("Processed 2 queued entries.", self.command("convert"))
        self.assertIn("Approved 2 drafts.", self.command("approve", "--clean"))
        self.assertIn("Applied 2 drafts", self.command("apply"))
        bodies = [load_article(path)[1] for path, _, _, _ in Repository(self.collection).scan()]
        self.assertTrue(any("Set dial" in body for body in bodies))
        self.assertTrue(any("fictional relay" in body for body in bodies))
