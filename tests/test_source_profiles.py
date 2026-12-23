"""Exercise private profiles, reviewed assignment changes, and CSV matching with fictional data."""

import csv
from io import StringIO
import re
import shutil
import sqlite3
from contextlib import closing
import unittest
from unittest.mock import patch
from urllib.parse import urlencode

from kbforge.importing import Source
from kbforge.repository import Repository, article_source, initialize_collection, write_json
from kbforge.source_catalog import SourceCatalog
from kbforge.source_profiles import EXCLUDED, RESTORE, UNASSIGNED, profiles
from test_source_catalog import SourceCatalogFixture


class SourceProfilesTest(SourceCatalogFixture, unittest.TestCase):
    def put_profile(self, key, label, view="text", template="", *, update=False, status=303):
        return self.request("/sources/profiles", {"action": "update" if update else "create",
                            "key": key, "label": label, "preferred_view": view, "template": template}, status=status)[1]

    def preview(self, target, *record_ids, **filters):
        scope = "selected" if record_ids else "filtered"
        return self.request("/sources/assign", {"action": "bulk", "destination": target, "scope": scope,
                            "source_record": record_ids, **filters})[1]

    def apply(self, page, *, acknowledge=False, status=200):
        token = re.search(rb'name="preview" value="([^"]+)"', page)
        self.assertIsNotNone(token, page[:400])
        fields = {"action": "apply", "preview": token[1].decode(), "acknowledge": "yes" if acknowledge else ""}
        return self.request("/sources/assign", fields, status=status)[1]

    def assignments(self):
        with self.catalog.connect() as db:
            return {row[0]: (row[1], bool(row[2])) for row in db.execute(
                "SELECT record_id, profile_key, excluded FROM source_assignments ORDER BY record_id"
            )}

    @staticmethod
    def extracted(path, filename, ocr):
        markup = article_source({"title": filename.rsplit(".", 1)[0]}, "Fictional adjustable fixture.")
        return Source({"source.md": markup.encode()}, {}), "", "Fictional adjustable fixture.", "full", "standard", []

    def test_profiles_apply_preferences_and_filter_the_collection(self):
        config = self.repo.config
        config["templates"]["lab-note"] = {"label": "Lab note", "sections": []}
        write_json(self.repo.path("kbforge.yaml"), config)
        self.repo = Repository(self.collection)
        self.assertFalse(self.catalog.ready())
        self.assertIn(b"Manage source profiles", self.request("/settings")[1])
        self.put_profile("bench", "Bench manuals", "original", "lab-note")
        self.put_profile("drawings", "Signal drawings", "preview")
        self.put_profile("text-notes", "Fictional text notes")
        self.request("/sources/profiles", {"action": "default-profile", "default_profile": "missing"}, status=400)
        self.request("/sources/profiles", {"action": "default-profile", "default_profile": "bench"}, status=303)
        self.assertIn(b"already exists", self.put_profile("bench", "Another label", status=400))
        self.assertIn(b"existing collection article template", self.put_profile("other", "Fictional", template="missing", status=400))
        self.assertIn(b"distinct from the other", self.put_profile("copy", "BENCH MANUALS", status=400))

        self.source("Handbooks/Fixture-Manual.docx", b"Fictional Word")
        self.source("Diagrams/Fixture-Drawing.pdf", b"%PDF-1.4 synthetic")
        self.source("Handbooks/Fixture-Note.docx", b"Fictional Note")
        with patch("kbforge.source_catalog.extract", side_effect=self.extracted):
            self.index()
        manual = self.record("Fixture-Manual")
        drawing = self.record("Fixture-Drawing")
        note = self.record("Fixture-Note")
        self.assertIn(b'<option value="bench" selected>Bench manuals</option>',
                      self.request(f"/sources?record={manual}")[1])
        preview = self.preview("bench", manual)
        self.assertIn(b"Fixture-Manual", preview)
        self.assertNotIn(b"Fixture-Note", preview)
        self.assertEqual(self.assignments(), {})
        self.apply(preview)
        self.put_profile("bench", "Bench handbooks", "original", "lab-note", update=True)
        self.assertEqual(self.assignments()[manual], ("bench", False))
        listing = self.request("/sources?profile=bench")[1]
        self.assertIn(b"Bench handbooks", listing)
        self.assertIn(f'<h2><a href="/sources/original?record={manual}">'.encode(), listing)
        self.assertNotIn(b"Fixture-Note", listing)
        self.assertIn(b'<option value="lab-note" selected>Lab note</option>',
                      self.request(f"/sources/review?record={manual}")[1])
        self.assertIn(b"Fixture-Note", self.request("/sources?profile=%40unassigned")[1])

        folder = (self.roots[0] / "Diagrams").as_posix()
        planned = self.preview("drawings", folder=folder, file_format=".pdf")
        self.assertIn(b"Fixture-Drawing", planned)
        self.assertNotIn(b"Fixture-Manual", planned)
        self.apply(planned)
        real_which = shutil.which
        with patch("kbforge.source_catalog_ui.shutil.which",
                   side_effect=lambda name: name if name in {"pdftoppm", "pdfinfo"} else real_which(name)):
            listing = self.request("/sources?" + urlencode({"folder": folder, "file_format": ".pdf",
                                                            "profile": "drawings", "indexing": "indexed"}))[1]
        self.assertIn(f'<h2><a href="/sources/page?record={drawing}&amp;location='.encode(), listing)
        self.assertNotIn(b"Fixture-Manual", listing)
        self.apply(self.preview("text-notes", note))
        self.assertIn(f'href="/sources?record={note}#source-text"'.encode(),
                      self.request("/sources?profile=text-notes")[1])
        with self.catalog.connect(write=True) as db, db:
            db.execute("UPDATE records SET pending=1 WHERE id=?", (note,))
        self.assertIn(b"Fixture-Note", self.request("/sources?indexing=pending")[1])
        self.assertNotIn(b"Fixture-Drawing", self.request("/sources?indexing=pending")[1])
        with patch("kbforge.source_catalog.extract", side_effect=self.extracted):
            self.index()
        self.assertEqual(self.assignments()[manual], ("bench", False))

        for number in range(52):
            self.source(f"Fictional-Bulk-{number:02}.doc", f"Fictional source {number}".encode())
        self.index()
        bulk = self.preview("bench", q="Fictional-Bulk")
        self.assertIn(b"52 sources will change", bulk)
        self.apply(bulk)
        with self.catalog.connect() as db:
            selection = sorted(self.catalog.matching_ids(db, "Fictional-Bulk", profile="bench"))[:50]
        selected = self.preview(UNASSIGNED, *selection, q="Fictional-Bulk", profile="bench")
        self.assertIn(b"50 sources will change", selected)
        self.apply(selected)
        with self.catalog.connect() as db:
            self.assertEqual(self.catalog.records(db, "Fictional-Bulk", profile="bench")[1], 2)

        other = self.root / "second-collection"
        initialize_collection(other, "Fictional Other Collection", "OTHER", 4, "en-US")
        other_catalog = SourceCatalog(Repository(other))
        other_catalog.initialize()
        with other_catalog.connect() as db:
            self.assertEqual(profiles(db), [])
            self.assertEqual(db.execute("SELECT count(*) FROM source_assignments").fetchone()[0], 0)

    def test_exclusion_restore_and_stale_bulk_preview_preserve_mappings(self):
        original = self.source("Fictional-Relay.docx", b"Fictional relay")
        self.source("Fictional-Switch.docx", b"Fictional panel")
        with patch("kbforge.source_catalog.extract", side_effect=self.extracted):
            self.index()
        relay = self.record("Fictional-Relay")
        panel = self.record("Fictional-Switch")
        self.put_profile("maintenance", "Fictional maintenance")
        self.apply(self.preview("maintenance", relay))
        stale = self.preview(EXCLUDED, relay, panel)
        self.apply(self.preview("maintenance", panel))
        self.assertIn(b"changed after preview", self.apply(stale, status=400))
        self.assertEqual(self.assignments(), {relay: ("maintenance", False), panel: ("maintenance", False)})

        self.apply(self.preview(EXCLUDED, relay))
        self.assertNotIn(b"Fictional-Relay", self.request("/sources")[1])
        self.assertIn(b"Fictional-Relay", self.request("/sources?profile=%40excluded")[1])
        detail = self.request(f"/sources?record={relay}")[1]
        self.assertIn(b"Excluded", detail)
        self.assertIn(str(original).encode(), detail)
        self.assertNotIn(b"Review a new draft", detail)
        self.assertIn(b"Restore this excluded source", self.request(f"/sources/review?record={relay}", status=400)[1])
        self.request("/sources/review", {"record": relay, "action": "apply", "signature": "invalid"}, status=400)
        with patch("kbforge.source_catalog.extract", side_effect=self.extracted):
            self.index()
        self.assertEqual(self.assignments()[relay], ("maintenance", True))
        restored = self.preview(RESTORE, relay, profile=EXCLUDED)
        self.apply(restored)
        self.assertEqual(self.assignments()[relay], ("maintenance", False))
        self.assertIn(b"Fictional-Relay", self.request("/sources?profile=maintenance")[1])
        self.apply(self.preview(UNASSIGNED, relay))
        self.assertNotIn(relay, self.assignments())
        self.assertIn(b"Fictional-Relay", self.request("/sources?profile=%40unassigned")[1])
        self.assertEqual(original.read_bytes(), b"Fictional relay")
        self.assertEqual(list(self.repo.scan()), [])

    def test_csv_resolves_aliases_and_surfaces_unknown_labels_and_conflicts(self):
        one = self.source("Fictional-Valve.doc", b"Fictional valve", duplicate=b"Fictional valve")
        alias = self.source("Fictional-Copy.doc", one.read_bytes(), root=1, duplicate=one.read_bytes())
        self.source("Fictional-Caliper.doc", b"Fictional caliper")
        self.index()
        valve = self.record("Fictional-Valve")
        caliper = self.record("Fictional-Caliper")
        self.put_profile("bench", "Fictional bench")
        self.put_profile("general", "Fictional general")
        self.apply(self.preview("general", caliper))

        def csv_preview(rows):
            stream = StringIO()
            writer = csv.writer(stream)
            writer.writerow(["record_id", "original_path", "profile"])
            writer.writerows(rows)
            return self.request("/sources/assign", {"action": "csv", "csv": "\ufeff" + stream.getvalue()})[1]

        rejected = csv_preview([(valve, "", "Fictional bench"), ("", alias, "general"), (caliper, "", "Unknown label")])
        self.assertIn(b"conflicting assignments", rejected)
        self.assertIn(b"unknown profile label or key", rejected)
        self.assertNotIn(b"Apply assignments", rejected)
        self.assertEqual(self.assignments(), {caliper: ("general", False)})
        self.put_profile("bench", "Fictional bench reference", update=True)
        self.assertIn(b"unknown profile label", csv_preview([(valve, "", "Fictional bench")]))
        good = csv_preview([("", alias, "Fictional bench reference"), (valve, "", "bench"), (caliper, "", "bench")])
        self.assertIn(b"2 sources will change", good)
        self.assertIn(b"Replaces saved assignment", good)
        self.assertIn(b"acknowledge", self.apply(good, status=400))
        self.assertEqual(self.assignments(), {caliper: ("general", False)})
        self.apply(good, acknowledge=True)
        self.assertEqual(self.assignments(), {valve: ("bench", False), caliper: ("bench", False)})
        self.assertEqual(self.record("Fictional-Copy"), valve)
        self.assertIn(b"expired or was already applied", self.apply(good, acknowledge=True, status=400))

    def test_existing_catalog_upgrades_without_reindexing(self):
        self.source("Fictional-Legacy.doc", b"Fictional legacy file")
        self.index()
        with closing(sqlite3.connect(self.catalog.database)) as db:
            db.executescript("DROP TABLE source_assignments; DROP TABLE source_profiles; "
                             "DROP TABLE source_assignment_previews; PRAGMA user_version=0;")
        self.assertIn(b"Fictional-Legacy.doc", self.request("/sources")[1])
        self.assertIn(b"Unassigned", self.request("/sources?profile=%40unassigned")[1])
        self.put_profile("retained", "Fictional retained originals")
        with self.catalog.connect() as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 3)
            self.assertEqual(self.catalog.summary(db)["records"], 1)
            self.assertEqual(profiles(db)[0]["key"], "retained")
        self.request("/sources/profiles", remote=True, status=404)
