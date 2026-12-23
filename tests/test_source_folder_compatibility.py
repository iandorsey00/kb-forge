"""Verify relocated sources and side-by-side folder publication."""

import unittest
from unittest.mock import patch

from kbforge.repository import load_article
from test_source_catalog import SourceCatalogFixture, vector_pdf


class SourceFolderCompatibilityTest(SourceCatalogFixture, unittest.TestCase):
    def test_rescan_preserves_link_and_profile_after_a_move(self):
        from kbforge.source_profiles import apply_preview, plan_assignments, preview, save_profile

        data = vector_pdf()
        original = self.source("Original drawing.pdf", data)
        self.index()
        record_id = self.record("Original drawing")
        article = self.repo.create({"title": "Drawing notes", "owner": "Support", "language": "en-US", "type": "article"})
        with self.catalog.lock(), self.catalog.connect(write=True) as db:
            save_profile(db, self.repo, "drawing", "Drawing", "original", "", create=True)
            apply_preview(db, preview(db, plan_assignments(db, {record_id: "drawing"})))
            self.catalog.link(db, record_id, article.parent.name, article.stem)

        original.unlink()
        with self.db:
            self.db.execute("INSERT INTO scans VALUES (3, 1, 'complete')")
        self.assertEqual(self.index()["fresh_scan_changes"]["moved_paths"], 0)
        moved = self.source("Relocated/Renamed drawing.pdf", data, root=1)
        self.assertEqual(self.index()["fresh_scan_changes"]["moved_paths"], 1)
        self.assertEqual(self.record("Renamed drawing"), record_id)
        self.assertEqual(self.record("Original drawing"), record_id)
        self.assertEqual(self.index()["fresh_scan_changes"]["moved_paths"], 0)

        with self.catalog.connect() as db:
            self.assertEqual(self.catalog.record(db, record_id)["profile_key"], "drawing")
            self.assertEqual(self.catalog.location(db, record_id)["original_path"], str(moved))
            self.assertEqual([row["original_path"] for row in self.catalog.former_locations(db, record_id)], [str(original)])
            self.assertEqual(db.execute("SELECT article_id FROM article_links WHERE record_id = ?",
                                        (record_id,)).fetchone()[0], article.parent.name)
        self.assertEqual(self.request(f"/sources/original?record={record_id}")[1], data)
        self.assertIn(b"Former locations", self.request(f"/sources?record={record_id}")[1])

        replacement = vector_pdf() + b"\n% Different document\n"
        original.write_bytes(replacement)
        with self.db:
            self.db.execute("UPDATE files SET size_bytes = ?, modified_ns = ? WHERE original_path = ?",
                            (len(replacement), original.stat().st_mtime_ns, str(original)))
            self.db.execute("UPDATE locations SET last_seen_scan_id = 3 WHERE file_id = 1")
        self.assertEqual(self.index()["records"], 2)
        self.assertEqual(self.record("Renamed drawing"), record_id)
        with self.catalog.connect() as db:
            self.assertEqual(len(self.catalog.matching_ids(db, "Original drawing")), 2)

    def test_rescan_leaves_multiple_byte_identical_destinations_for_review(self):
        data = vector_pdf()
        original = self.source("Disappearing drawing.pdf", data)
        self.index()
        record_id = self.record("Disappearing drawing")
        original.unlink()
        with self.db:
            self.db.execute("INSERT INTO scans VALUES (3, 1, 'complete')")
        self.source("One candidate.pdf", data, root=1)
        self.source("Another candidate.pdf", data, root=1)
        changes = self.index()["fresh_scan_changes"]
        self.assertEqual(changes["moved_paths"], 0)
        self.assertEqual(changes["move_matches_needing_review"], 1)
        with self.catalog.connect() as db:
            self.assertEqual(self.catalog.locations(db, record_id)[0]["status"], "missing")
            self.assertEqual(self.catalog.former_locations(db, record_id), [])

    def test_folder_publication_preserves_originals_and_skips_its_own_pdf_on_rescan(self):
        from kbforge.source_folder_publication import apply_exports, plan_exports
        from kbforge.repository import save_article
        from kbforge.source_profiles import apply_preview, plan_assignments, preview, save_profile

        data = vector_pdf()
        original = self.source("Drawing notes.pdf", data)
        self.index()
        record_id = self.record("Drawing notes")
        article = self.repo.create({"title": "Drawing notes", "owner": "Support", "language": "en-US", "type": "article"})
        with self.catalog.lock(), self.catalog.connect(write=True) as db:
            save_profile(db, self.repo, "article", "Article", "text", "", create=True)
            apply_preview(db, preview(db, plan_assignments(db, {record_id: "article"})))
            self.catalog.link(db, record_id, article.parent.name, article.stem)
            self.assertEqual(plan_exports(self.catalog, db, "Article", set())[0], {})
        metadata, _ = load_article(article)
        save_article(article, {**metadata, "status": "published"}, "Fictional published instructions.")
        with self.catalog.connect() as db:
            planned, _, _ = plan_exports(self.catalog, db, "Article", set())
        entry, = planned.values()
        self.assertTrue(entry.destination.parent.samefile(original.parent))
        entry.destination.write_bytes(b"Existing file")
        with self.assertRaisesRegex(ValueError, "destination changed"):
            apply_exports(self.catalog, "Article", set(), planned)
        self.assertEqual(entry.destination.read_bytes(), b"Existing file")
        entry.destination.unlink()
        with patch("kbforge.source_folder_publication.export_pdf", return_value=data):
            self.assertEqual(apply_exports(self.catalog, "Article", set(), planned), 1)
        self.assertEqual(original.read_bytes(), data)
        self.assertEqual(entry.destination.read_bytes(), data)
        with self.catalog.connect() as db:
            planned, existing, conflicts = plan_exports(self.catalog, db, "Article", set())
        self.assertEqual((planned, existing, conflicts), ({}, {entry.destination}, set()))
        self.source(entry.destination.name, data)
        report = self.index()
        self.assertEqual(report["records"], 1)
        self.assertEqual(report["fresh_scan_changes"]["published_copies_skipped"], 1)
