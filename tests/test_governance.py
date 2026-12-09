"""Phase 2 acceptance using a disposable fictional collection."""
from datetime import date
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZipFile
import shutil

from kbforge import bulk, publication
from kbforge.backup import backup_collections
from kbforge.governance import record_review, review_flags
from kbforge.history import compare, history_entries, restore, restore_signature, snapshot
from kbforge.repository import Repository, load_article, record_article_edit, save_article, write_json
from kbforge.site_release import active_release, load_release, rollback_site

EXAMPLE = Path(__file__).resolve().parents[1] / "example"


class GovernanceTest(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        root = self.root / "collection"
        shutil.copytree(EXAMPLE, root)
        self.repo = Repository(root)
        self.article = self.repo.article_path("FIELD-000001", "en-US")
        self.translation = self.repo.article_path("FIELD-000001", "zh-CN")
        self.name = "preview"
        self.target = self.root / "published"
        self.repo.config["publication_destinations"] = {self.name: "../published"}
        self.configure()

    def configure(self):
        write_json(self.repo.root / "kbforge.yaml", self.repo.config)
        self.repo = Repository(self.repo.root)

    def edit(self, path, **updates):
        meta, body = load_article(path)
        record_article_edit(meta, body)
        save_article(path, {**meta, **updates}, body + "\nFictional maintenance note.\n", raw_body=True)

    def test_revision_comparison_restore_and_backup(self):
        original, body = load_article(self.article)
        translation = self.translation.read_bytes()
        asset = next((self.article.parent / "assets").glob("*"))
        with snapshot(self.repo, "FIELD-000001", "Before replacing the example", attribution="Test operator"):
            self.edit(self.article, title="Revised field display guide")
            (asset.parent / "additional.png").write_bytes(asset.read_bytes())

        ((ref, _, _),) = history_entries(self.repo, "FIELD-000001")
        record, metadata, diff, assets, _ = compare(self.repo, "FIELD-000001", "en-US", ref)
        self.assertEqual(record["attribution"], "Test operator")
        self.assertIn(("title", original["title"], "Revised field display guide"), metadata)
        self.assertIn("+Fictional maintenance note.", diff)
        self.assertIn(("additional.png", "Added"), assets)
        stale = restore_signature(self.repo, "FIELD-000001", "en-US", ref)
        self.edit(self.article, description="Intervening edit")
        with self.assertRaisesRegex(ValueError, "changed after"):
            restore(self.repo, "FIELD-000001", "en-US", ref, stale)
        current, _ = load_article(self.article)
        fresh = restore_signature(self.repo, "FIELD-000001", "en-US", ref)
        self.assertTrue(restore(self.repo, "FIELD-000001", "en-US", ref, fresh))
        restored, restored_body = load_article(self.article)
        self.assertEqual(restored["title"], original["title"])
        self.assertEqual(restored["revision"], current["revision"] + 1)
        self.assertEqual(restored_body, body)
        self.assertEqual(self.translation.read_bytes(), translation)
        self.assertFalse(restore(self.repo, "FIELD-000001", "en-US", ref,
                                 restore_signature(self.repo, "FIELD-000001", "en-US", ref)))
        self.assertEqual(len(history_entries(self.repo, "FIELD-000001")), 2)

        archive = self.root / "backup.zip"
        backup_collections(self.repo.root, archive)
        self.assertTrue(self.repo.path("registry", "backup-status.json").is_file())
        output = self.root / "restored"
        with ZipFile(archive) as backup:
            self.assertIsNone(backup.testzip())
            backup.extractall(output)
        restored_repo = Repository(output / "collection")
        self.assertEqual(load_article(restored_repo.article_path("FIELD-000001", "en-US")), (restored, body))
        self.assertEqual(len(history_entries(restored_repo, "FIELD-000001")), 2)

    def test_review_intervals_and_non_substantive_record(self):
        today = date(2030, 1, 1)
        meta, body = load_article(self.article)
        for value, expected in (
            ("", {"missing"}), ("2029-12-31", {"overdue"}),
            ("2030-01-31", {"due30", "due60", "due90"}),
            ("2030-02-01", {"due60", "due90"}), ("2030-04-01", {"due90"}),
            ("2030-04-02", set()),
        ):
            self.assertEqual(review_flags({**meta, "review_on": value}, None, today), expected)
        self.assertIn("translations", review_flags({**meta, "translation_of": "zh-CN", "source_revision": 1},
                                                        {"revision": 2}, today))
        self.assertFalse(review_flags({**meta, "status": "retired"}, None, today))

        old = sha256(self.article.read_bytes()).hexdigest()
        args = dict(next_date="2030-06-01", outcome="unchanged", attribution="Test reviewer", today=today)
        self.assertTrue(record_review(self.repo, self.article, signature=old, **args))
        updated, same = load_article(self.article)
        self.assertEqual(updated["revision"], meta["revision"])
        self.assertEqual(updated["updated_on"], meta["updated_on"])
        self.assertEqual(updated["_kbforge_last_review"]["outcome"], "unchanged")
        self.assertEqual(same, body)
        with self.assertRaisesRegex(ValueError, "No changes"):
            record_review(self.repo, self.article, signature=old, **args)
        self.assertFalse(record_review(self.repo, self.article,
                                       signature=sha256(self.article.read_bytes()).hexdigest(), **args))
        self.assertEqual(len(history_entries(self.repo, "FIELD-000001")), 1)

    def test_bulk_scope_stale_alias_custom_values_and_rollback(self):
        self.repo.config["catalog"] = {"category_aliases": {"Field support": ["Support desk"]}}
        self.repo.config["metadata_fields"] = {"display-count": {"type": "integer"}}
        self.configure()
        selected = "FIELD-000001/en-US,FIELD-000002/en-US"
        other = self.translation.read_bytes()
        edition = self.repo.article_path("FIELD-000002", "en-US")
        args = (selected, "categories", "add", "Support desk, Test fixtures")
        before = {path: path.read_bytes() for path in (self.article, edition)}
        signature = bulk.build_plan(self.repo, *args)[0]
        from kbforge import renumber
        original_replace = renumber.os.replace

        def fail_second(source, target):
            if target == edition and str(source).endswith(".new"):
                raise OSError("synthetic disk failure")
            return original_replace(source, target)

        with patch("kbforge.renumber.os.replace", side_effect=fail_second):
            with self.assertRaisesRegex(OSError, "synthetic"):
                bulk.apply_bulk(self.repo, *args, signature)
        self.assertEqual({path: path.read_bytes() for path in before}, before)
        self.assertFalse(history_entries(self.repo, "FIELD-000001"))
        self.edit(edition, owner="Example reviewer")
        with self.assertRaisesRegex(ValueError, "No changes"):
            bulk.apply_bulk(self.repo, *args, signature)
        signature = bulk.build_plan(self.repo, *args)[0]
        self.assertEqual(bulk.apply_bulk(self.repo, *args, signature), 2)
        self.assertEqual(self.translation.read_bytes(), other)
        for path in before:
            self.assertEqual(load_article(path)[0]["categories"].count("Field support"), 1)
            self.assertIn("Test fixtures", load_article(path)[0]["categories"])
            self.assertEqual(len(history_entries(self.repo, path.parent.name)), 1)
        self.assertEqual(bulk.apply_bulk(self.repo, *args, bulk.build_plan(self.repo, *args)[0]), 0)
        args = (selected, "display-count", "replace", "4")
        self.assertEqual(bulk.apply_bulk(self.repo, *args, bulk.build_plan(self.repo, *args)[0]), 2)
        self.assertEqual(load_article(edition)[0]["display-count"], 4)

    def test_publication_policies_output_verification_and_rollback(self):
        self.edit(self.article, review_on="2000-01-01")
        self.repo.config["publication_policy"] = {"overdue_reviews": "block", "outdated_translations": "warn"}
        self.configure()
        args = dict(pdf=False, api=True)
        blocked = publication.inspect(self.repo, self.name, **args)
        self.assertTrue(blocked.blocked)
        self.assertTrue(any(level == "Error" and "overdue" in message for level, _, message in blocked.findings))
        self.assertFalse(self.target.exists())
        self.repo.config["publication_policy"]["overdue_reviews"] = "warn"
        self.configure()
        plan = publication.inspect(self.repo, self.name, **args)
        self.assertFalse(plan.blocked, plan.findings)
        self.assertTrue(any(translation for _, _, translation in plan.changes))
        _, first, _ = publication.apply(self.repo, self.name, **args, expected=plan.signature)
        self.assertEqual(active_release(self.target), first)
        first_root, _ = load_release(self.target, first)
        self.assertTrue((first_root / "api/v1/catalog.json").is_file())

        self.edit(self.article, owner="Example reviewer")
        with self.assertRaisesRegex(ValueError, "No release was activated"):
            publication.apply(self.repo, self.name, **args, expected=plan.signature)
        plan = publication.inspect(self.repo, self.name, **args)
        with patch("kbforge.site_release.export_html", side_effect=ValueError("synthetic render failure")):
            with self.assertRaisesRegex(ValueError, "synthetic render failure"):
                publication.apply(self.repo, self.name, **args, expected=plan.signature)
        self.assertEqual(active_release(self.target), first)
        self.assertEqual([first_root], list((self.target / "releases").iterdir()))
        _, second, _ = publication.apply(self.repo, self.name, **args, expected=plan.signature)
        source = self.article.read_bytes()
        with self.assertRaisesRegex(ValueError, "changed"):
            rollback_site(self.repo, self.name, release_id=first, apply=True, expected_current=first)
        rollback_site(self.repo, self.name, release_id=first, apply=True, expected_current=second)
        self.assertEqual(active_release(self.target), first)
        self.assertEqual(self.article.read_bytes(), source)
        second_root, _ = load_release(self.target, second)
        (second_root / "index.html").unlink()
        with self.assertRaisesRegex(ValueError, "incomplete|homepage"):
            rollback_site(self.repo, self.name, release_id=second, apply=True)
        self.assertEqual(active_release(self.target), first)

    def test_preflight_blocks_bad_data_and_labels_retired_editions(self):
        args = dict(pdf=False, api=False)
        plan = publication.inspect(self.repo, self.name, **args)
        self.assertFalse(plan.blocked, plan.findings)
        _, first, _ = publication.apply(self.repo, self.name, **args, expected=plan.signature)
        retired = self.repo.article_path("FIELD-000003", "zh-CN")
        metadata, body = load_article(retired)
        save_article(retired, {**metadata, "status": "retired"}, body, raw_body=True)
        self.assertIn(("retired", "FIELD-000003"), [(kind, row["id"])
                      for kind, row, _ in publication.inspect(self.repo, self.name, **args).changes])

        metadata, body = load_article(self.article)
        save_article(self.article, {**metadata, "owner": ""}, body + "\n![Missing](assets/missing.svg)\n", raw_body=True)
        finding = publication.inspect(self.repo, self.name, **args)
        self.assertTrue(finding.blocked)
        self.assertTrue(any(level == "Error" and "owner" in message for level, _, message in finding.findings))
        self.assertTrue(any(level == "Error" and "missing.svg" in message for level, _, message in finding.findings))
        with self.assertRaisesRegex(ValueError, "Publication is blocked"):
            publication.apply(self.repo, self.name, **args, expected=finding.signature)
        self.assertEqual(active_release(self.target), first)

    def test_restore_rolls_back_asset_when_edition_install_fails(self):
        image = next((self.article.parent / "assets").glob("*.png"))
        extra = image.with_name("phase-two-test.png")
        extra.write_bytes(image.read_bytes())
        metadata, body = load_article(self.article)
        save_article(self.article, metadata, body + "\n![Bench](assets/phase-two-test.png)\n", raw_body=True)
        with snapshot(self.repo, "FIELD-000001", "Before removing the test image"):
            extra.unlink()
            save_article(self.article, metadata, body, raw_body=True)
        ((ref, _, _),) = history_entries(self.repo, "FIELD-000001")
        signature = restore_signature(self.repo, "FIELD-000001", "en-US", ref)
        before = self.article.read_bytes()
        other = self.translation.read_bytes()
        from os import replace

        def fail_edition(source, target):
            if target == self.article and str(source).endswith(".new"):
                self.assertTrue(extra.is_file(), "The asset must already have been installed.")
                raise OSError("synthetic edition install failure")
            return replace(source, target)

        with patch("kbforge.article_changes.os.replace", side_effect=fail_edition):
            with self.assertRaisesRegex(OSError, "edition install failure"):
                restore(self.repo, "FIELD-000001", "en-US", ref, signature)
        self.assertEqual(self.article.read_bytes(), before)
        self.assertEqual(self.translation.read_bytes(), other)
        self.assertFalse(extra.exists())
        self.assertFalse(self.repo.path("registry", ".article-recovery").exists())
        self.assertEqual(len(history_entries(self.repo, "FIELD-000001")), 1)

    def test_bulk_fences_collection_until_failed_rollback_can_recover(self):
        from kbforge.article_changes import recover_article_update
        from os import replace

        second = self.repo.article_path("FIELD-000002", "en-US")
        args = ("FIELD-000001/en-US,FIELD-000002/en-US", "owner", "replace", "Test workshop team")
        signature = bulk.build_plan(self.repo, *args)[0]
        originals = {path: path.read_bytes() for path in (self.article, second)}

        def fail_install_and_undo(source, target):
            if ((target == second and str(source).endswith(".new"))
                    or (target == self.article and str(source).endswith(".undo"))):
                raise OSError("synthetic filesystem failure")
            return replace(source, target)

        with patch("kbforge.article_changes.os.replace", side_effect=fail_install_and_undo):
            with self.assertRaisesRegex(ValueError, "requires recovery"):
                bulk.apply_bulk(self.repo, *args, signature)
        self.assertNotEqual(self.article.read_bytes(), originals[self.article])
        self.assertEqual(second.read_bytes(), originals[second])
        self.assertTrue(self.repo.path("registry", ".article-recovery", "0.original").is_file())
        with self.assertRaisesRegex(ValueError, "requires recovery"):
            backup_collections(self.repo.root, self.root / "partial.zip")
        self.assertFalse((self.root / "partial.zip").exists())
        with self.assertRaisesRegex(ValueError, "requires recovery"):
            bulk.apply_bulk(self.repo, *args, signature)
        self.assertTrue(recover_article_update(self.repo))
        self.assertFalse(recover_article_update(self.repo))
        self.assertEqual({path: path.read_bytes() for path in originals}, originals)
        self.assertFalse(self.repo.path("registry", ".article-recovery").exists())

    def test_publish_and_rollback_leave_previous_pointer_when_activation_fails(self):
        args = dict(pdf=False, api=True)
        first_plan = publication.inspect(self.repo, self.name, **args)
        _, first, _ = publication.apply(self.repo, self.name, **args, expected=first_plan.signature)
        self.edit(self.article, title="Updated bench guide")
        second_plan = publication.inspect(self.repo, self.name, **args)
        current = (self.target / "index.html").read_bytes()
        original_dirs = set((self.target / "releases").iterdir())
        with patch("kbforge.site_release.switch_release", side_effect=OSError("synthetic pointer failure")):
            with self.assertRaisesRegex(OSError, "pointer failure"):
                publication.apply(self.repo, self.name, **args, expected=second_plan.signature)
        self.assertEqual(set((self.target / "releases").iterdir()), original_dirs)
        self.assertEqual((self.target / "index.html").read_bytes(), current)
        _, second, _ = publication.apply(self.repo, self.name, **args, expected=second_plan.signature)
        desired = self.article.read_bytes()
        with patch("kbforge.site_release.switch_release", side_effect=OSError("synthetic pointer failure")):
            with self.assertRaisesRegex(OSError, "pointer failure"):
                rollback_site(self.repo, self.name, release_id=first, apply=True)
        self.assertEqual(active_release(self.target), second)
        self.assertEqual(self.article.read_bytes(), desired)

    def test_v016_import_snapshot_without_manifest_can_restore(self):
        path = self.repo.path("history", "imports", "FIELD-000001", "20260101T120000Z-a1b2c3d4")
        path.parent.mkdir(parents=True)
        shutil.copytree(self.article.parent, path)
        original, _ = load_article(self.article)
        self.edit(self.article, title="Revised field display guide")
        ((ref, folder, record),) = history_entries(self.repo, "FIELD-000001")
        self.assertEqual(path, folder)
        self.assertEqual(record["summary"], "Before package update")
        self.assertTrue(restore(self.repo, "FIELD-000001", "en-US", ref,
                                restore_signature(self.repo, "FIELD-000001", "en-US", ref)))
        restored, _ = load_article(self.article)
        self.assertEqual(restored["title"], original["title"])
        self.assertEqual(restored["revision"], original["revision"] + 2)

    def test_process_exit_keeps_originals_for_cli_recovery(self):
        import subprocess
        import sys
        second = self.repo.article_path("FIELD-000002", "en-US")
        originals = {path: path.read_bytes() for path in (self.article, second)}
        script = """
import os
from pathlib import Path
import sys
from kbforge import bulk
from kbforge.repository import Repository

repo = Repository(sys.argv[1])
args = ("FIELD-000001/en-US,FIELD-000002/en-US", "owner", "replace", "Test workshop team")
signature = bulk.build_plan(repo, *args)[0]
replace = os.replace
def interrupted(source, target):
    if Path(source).name == "1.new":
        os._exit(91)
    return replace(source, target)
os.replace = interrupted
bulk.apply_bulk(repo, *args, signature)
"""
        cwd = EXAMPLE.parent
        child = subprocess.run([sys.executable, "-B", "-c", script, str(self.repo.root)], cwd=cwd, check=False)
        self.assertEqual(child.returncode, 91)
        self.assertNotEqual(self.article.read_bytes(), originals[self.article])
        self.assertEqual(second.read_bytes(), originals[second])
        command = [sys.executable, "-B", "-m", "kbforge", str(self.repo.root)]
        refused = subprocess.run([*command, "--validate"], cwd=cwd, capture_output=True, text=True)
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("requires recovery", refused.stderr)
        rejected = subprocess.run([*command, "--recover-article-update"], cwd=cwd, capture_output=True, text=True)
        self.assertNotEqual(rejected.returncode, 0)
        self.assertIn("Another collection write is active", rejected.stderr)
        # The child has exited and no other process can own this disposable lock.
        self.repo.path("registry", "allocate.lock").unlink()
        recovered = subprocess.run([*command, "--recover-article-update"], cwd=cwd, capture_output=True, text=True)
        self.assertEqual(recovered.returncode, 0, recovered.stderr)
        self.assertIn("rolled back", recovered.stdout)
        self.assertEqual({path: path.read_bytes() for path in originals}, originals)
