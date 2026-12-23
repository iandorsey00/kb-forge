"""Fictional recursive scan and local source review checks."""

from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
import re
import shutil
import unittest

from kbforge.app import main
from kbforge.pdf import export_pdf, pdf_available
from kbforge.repository import Repository, load_article, write_json
from kbforge.source_editorial import credited_source_author, date_suggestions
from test_source_catalog import SourceCatalogFixture, vector_pdf


class MigrationSourcesTest(SourceCatalogFixture, unittest.TestCase):
    def test_advisory_revision_dates_require_labels_tables_or_matching_credit(self):
        extracted = ("Author: Fictional Editor\nRelease date: 2025-01\nBy Fictional Editor — 2024-12-16\n"
                     "By Another Editor — 2026-03-14\nRevision date: 01/02/25")
        table = "| Revision | Date | Description |\n| --- | --- | --- |\n| 1 | 2024 | Initial drawing |"
        dates, ambiguous = date_suggestions(extracted, markdown=table, author=credited_source_author({}, extracted))
        self.assertEqual(dates, [("2024", "revision table, Markdown line 3"), ("2024-12-16", "credited byline"),
                                 ("2025-01", "labeled date")])
        self.assertTrue(ambiguous)
        self.assertEqual(date_suggestions("Filename: drawing-2025-01.pdf"), ([], False))

    def scan(self):
        with redirect_stdout(StringIO()) as output:
            self.assertEqual(main(["source-catalog", str(self.collection), "scan", "--source-root",
                                   str(self.roots[0]), "--source-root", str(self.roots[1])]), 0)
        return json.loads(output.getvalue())

    def test_scan_preserves_records_when_copied_moved_and_changed(self):
        manuals = self.roots[0] / "fictional"
        manuals.mkdir()
        source = manuals / "signal-r1.doc"
        revision = manuals / "signal-r2.doc"
        moved = manuals / "relocatable.doc"
        source.write_bytes(b"Fictional signal checks.")
        revision.write_bytes(b"Fictional signal checks revised.")
        moved.write_bytes(b"Fictional instructions for transport.")
        self.assertEqual(self.scan()["records"], 3)
        original_id = self.record("signal-r1")
        later_id = self.record("signal-r2")
        moved_id = self.record("relocatable")
        review = self.request(f"/sources?record={original_id}")[1]
        self.assertIn(b"Possible alternate editions", review)
        self.assertIn(b"Fictional Manuals", review)
        self.request("/sources", {"record": original_id, "action": "relate", "candidate": later_id,
                                  "decision": "prefer-other"}, status=303)
        self.assertIn(f"Preferred source #{later_id}".encode(), self.request(f"/sources?record={original_id}")[1])
        copy = self.roots[1] / "duplicate.doc"
        shutil.copyfile(source, copy)
        renamed = self.roots[1] / "moved-checks.doc"
        moved.rename(renamed)
        summary = self.scan()
        self.assertEqual(summary["records"], 3)
        self.assertEqual(summary["fresh_scan_changes"]["moved_paths"], 1)
        self.assertEqual(self.record("duplicate"), original_id)
        self.assertEqual(self.record("moved-checks"), moved_id)
        self.assertIn(b"relocatable.doc", self.request(f"/sources?record={moved_id}")[1])
        revision.write_bytes(b"Fictional checks with updated wording.")
        self.assertEqual(self.scan()["scan_changes"]["changed_paths"], 1)
        self.assertEqual(self.record("signal-r2"), later_id)
        self.assertEqual(source.read_bytes(), copy.read_bytes())

    @unittest.skipUnless(pdf_available() and shutil.which("pandoc"), "PDF libraries and Pandoc are required")
    def test_original_strategy_privately_reviews_date_and_eligibility_before_draft(self):
        original = self.source("fictional-reference.pdf", vector_pdf())
        config = self.repo.config
        config["templates"]["drawing"] = {"label": "Drawing", "sections": [], "presentation": "original-pdf"}
        write_json(self.repo.path("kbforge.yaml"), config)
        self.repo = Repository(self.collection)
        self.index()
        record = self.record("fictional-reference")
        self.request("/sources/profiles", {"action": "create", "key": "drawing", "label": "Drawings",
                                           "preferred_view": "original", "template": "drawing",
                                           "strategy": "original-pdf"}, status=303)
        _, form = self.request("/sources/assign", {"action": "bulk", "scope": "selected", "source_record": record,
                                                  "destination": "drawing"})
        approval = re.search(rb'name="preview" value="([^"]+)"', form)[1].decode()
        self.request("/sources/assign", {"action": "apply", "preview": approval})
        with self.catalog.connect(write=True) as db, db:
            # Model a PDF available for reference even though searchable extraction failed.
            db.execute("UPDATE records SET proposal=NULL, coverage='metadata' WHERE id=?", (record,))
            fingerprint = self.catalog.record(db, record)["fingerprint"]
        self.request("/sources", {"record": record, "action": "eligibility", "eligibility": "current",
                                  "fingerprint": fingerprint}, status=400)
        self.request("/sources/profiles", {"action": "ai-policy", "enabled": "yes"}, status=303)
        self.request("/sources", {"record": record, "action": "eligibility", "eligibility": "current",
                                  "fingerprint": fingerprint}, status=303)
        self.request("/sources", {"record": record, "action": "source-date", "source_revision_date": "2024-12",
                                  "date_evidence": "Earlier fictional estimate", "fingerprint": fingerprint}, status=303)
        self.request("/sources", {"record": record, "action": "source-date", "source_revision_date": "2024-12",
                                  "date_evidence": "Fictional title block on page 1", "fingerprint": fingerprint}, status=303)
        self.assertIn(b"Earlier fictional estimate", self.request(f"/sources?record={record}")[1])
        _, draft = self.request(f"/sources/review?record={record}")
        self.assertIn(b'name="source_revision_date" value="2024-12"', draft)
        form = {"record": record, "action": "preview", "title": "Fictional draft", "owner": "Fictional owner",
                "language": "en-US", "type": "drawing", "body": "", "source_revision_date": "2024-12"}
        _, reviewed = self.request("/sources/review", form)
        signature = re.search(rb'name="signature" value="([^"]+)"', reviewed)[1].decode()
        self.request("/sources/review", {**form, "action": "apply", "signature": signature, "confirm": "yes"}, status=400)
        self.request("/sources/review", {**form, "action": "apply", "signature": signature,
                                         "confirm": "yes", "acknowledge": "yes"}, status=303)
        path, = [path for path, _, _, _ in self.repo.scan()]
        metadata, _ = load_article(path)
        self.assertEqual(metadata["source_revision_date"], "2024-12")
        self.assertNotIn("date_evidence", metadata)
        self.assertNotIn("eligibility", metadata)
        self.assertEqual(export_pdf(self.repo, path), original.read_bytes())
