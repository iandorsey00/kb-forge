"""Collection settings and complete backup restoration use portable files."""

import json
from pathlib import Path
import shutil
from stat import S_IFLNK
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile, ZipInfo
from unittest.mock import patch

from kbforge.backup import backup_collections
from kbforge.collection_manager import CollectionWorkspaces
from kbforge.collection_restore import preview_restore, restore_collection, restore_folder_name
from kbforge.collection_settings import apply_settings, collection_settings, config_fingerprint, settings_findings
from kbforge.repository import Repository, write_json


class CollectionManagerTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.collection = self.root / "example"
        shutil.copytree(Path(__file__).resolve().parents[1] / "example", self.collection)
        self.repo = Repository(self.collection)

    def test_last_collection_is_reopened_only_if_available(self):
        recent = self.root / "recent.json"
        with patch("kbforge.collection_manager.local_recent_path", return_value=recent):
            manager = CollectionWorkspaces(None)
            self.assertIsNone(manager.last_collection())
            manager.remember(self.repo)
            self.assertEqual(CollectionWorkspaces(None).last_collection().root, self.repo.root)
            self.collection.rename(self.root / "moved")
            self.assertIsNone(CollectionWorkspaces(None).last_collection())

    def test_restore_name_stays_within_the_selected_parent(self):
        self.assertEqual(restore_folder_name("Fictional collection 恢复"), "Fictional collection 恢复")
        for name in ("", ".", "..", "../other", "other\\nested", "C:Other", "CON.txt", "name."):
            with self.subTest(name=name), self.assertRaises(ValueError):
                restore_folder_name(name)

    def test_settings_preserve_identifiers_and_detect_intervening_changes(self):
        ids = self.repo.path("registry", "ids.yaml")
        reserved = ids.read_bytes()
        article = self.repo.article_path("FIELD-000001", "en-US")
        original = article.read_bytes()
        values = {"name": "Fictional support", "description": "Field equipment notes", "prefix": "FIX",
                  "digits": "7", "start": "1", "separator": "_", "directory": str(self.root), "hours": "4"}
        previous = config_fingerprint(self.repo.config)
        proposed = config_fingerprint(collection_settings(self.repo, values))
        changed = {**self.repo.config, "description": "Intervening fictional edit"}
        write_json(self.repo.path("kbforge.yaml"), changed)
        with self.assertRaisesRegex(ValueError, "changed after preview"):
            apply_settings(self.repo, values, previous, proposed)
        self.assertEqual(Repository(self.collection).config, changed)
        latest = Repository(self.collection)
        plan = config_fingerprint(collection_settings(latest, values))
        apply_settings(latest, values, config_fingerprint(latest.config), plan)
        self.assertEqual(Repository(self.collection).next_id(), "FIX_0000001")
        self.assertEqual(ids.read_bytes(), reserved)
        self.assertEqual(article.read_bytes(), original)

    def test_advanced_preview_blocks_invalid_editions_and_cross_collection_outputs(self):
        config = self.repo.path("kbforge.yaml")
        original = config.read_bytes()
        values = {"name": "Fictional support", "prefix": "FIELD", "digits": "6", "start": "1", "separator": "-",
                  "advanced": "yes", "languages": "en-US", "templates": json.dumps(self.repo.config["templates"]),
                  "metadata_fields": "{}", "publication_destinations": "{}", "default_review_days": "90",
                  "missing_review_dates": "", "overdue_reviews": "block", "outdated_translations": "",
                  "workspace_name": "", "accent": "", "navigation": "", "background": "",
                  "brand_color": "#16564c", "workspace_logo": ""}
        proposed = collection_settings(self.repo, values)
        self.assertTrue(any(level == "Error" and "zh-CN" in str(path) for level, path, _ in settings_findings(self.repo, proposed)))
        with self.assertRaisesRegex(ValueError, "introduce article validation errors"):
            apply_settings(self.repo, values, config_fingerprint(self.repo.config), config_fingerprint(proposed))
        other = self.root / "Other fictional collection"
        shutil.copytree(self.collection, other)
        with self.assertRaisesRegex(ValueError, "destination separate"):
            collection_settings(self.repo, {**values, "publication_destinations": json.dumps({"test": str(other / "site")})})
        with self.assertRaisesRegex(ValueError, "backup directory outside"):
            collection_settings(self.repo, {**values, "directory": str(other / "archives"), "hours": "1"})
        self.assertEqual(config.read_bytes(), original)

    def test_appearance_settings_apply_without_changing_collection_name(self):
        config = self.repo.config
        ids = config["identifiers"]
        values = {"name": config["branding"]["name"], "prefix": ids["prefix"], "digits": str(ids["digits"]),
                  "start": str(ids["start"]), "separator": ids["separator"],
                  "advanced": "yes", "languages": ", ".join(config["languages"]), "default_review_days": "",
                  "missing_review_dates": "", "overdue_reviews": "", "outdated_translations": "",
                  "workspace_name": "", "accent": "", "navigation": "", "background": "",
                  "brand_color": "", "workspace_logo": "", "workspace_show_name": "hide",
                  "article_show_name": "hide", "pdf_paper": "A4", "pdf_layout": "centered-tiles"}
        proposed = collection_settings(self.repo, values)
        apply_settings(self.repo, values, config_fingerprint(config), config_fingerprint(proposed))
        saved = Repository(self.collection).config
        self.assertEqual(saved["branding"]["name"], config["branding"]["name"])
        self.assertFalse(saved["branding"]["show_name"])
        self.assertFalse(saved["workspace"]["show_name"])
        self.assertEqual(saved["publishing"]["paper"], "A4")
        self.assertEqual(saved["publishing"]["pdf_layout"], "centered-tiles")

    def test_restore_keeps_history_trash_and_registry_and_refuses_overwrite(self):
        for relative in ("history/FIELD-000001/保留.md", "trash/FIELD-000005/en-US.md"):
            path = self.collection / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("Synthetic recovery evidence", encoding="utf-8")
        output = self.root / "original.zip"
        backup_collections(self.collection, output)
        destination = self.root / "Restored collection"
        plan = preview_restore(output, destination)
        self.assertFalse(destination.exists())
        self.assertEqual(plan.folder, self.collection.name)
        self.assertGreater(plan.files, 5)
        self.assertEqual(restore_collection(output, destination, plan.fingerprint), destination)
        for relative in ("kbforge.yaml", "registry/ids.yaml", "history/FIELD-000001/保留.md", "trash/FIELD-000005/en-US.md"):
            self.assertEqual((self.collection / relative).read_bytes(), (destination / relative).read_bytes())
        with self.assertRaisesRegex(ValueError, "already exists"):
            restore_collection(output, destination, plan.fingerprint)

    def test_restore_blocks_changed_and_unsafe_archives(self):
        archive = self.root / "fixture.zip"
        root = self.root / "Restore target"
        backup_collections(self.collection, archive)
        plan = preview_restore(archive, root)
        with ZipFile(archive, "a") as package:
            package.writestr("example/new.txt", "Synthetic replacement")
        with self.assertRaisesRegex(ValueError, "changed after preview"):
            restore_collection(archive, root, plan.fingerprint)
        self.assertFalse(root.exists())
        config = self.repo.path("kbforge.yaml").read_bytes()
        for unsafe in ("example/../escaped.txt", "example/CON.txt", "example\\root.txt", "example/art/logo.txt"):
            with self.subTest(entry=unsafe):
                with ZipFile(archive, "w") as package:
                    package.writestr("example/kbforge.yaml", config)
                    package.writestr("example/Art/control.txt", "safe")
                    entry = ZipInfo(unsafe)
                    # ZipInfo normalizes backslashes on Windows. Restore the literal fixture name on disk.
                    entry.filename = unsafe
                    package.writestr(entry, "unsafe")
                with ZipFile(archive) as package:
                    self.assertEqual(package.infolist()[-1].orig_filename, unsafe)
                with self.assertRaisesRegex(ValueError, "unsafe|conflicting"):
                    preview_restore(archive, root)
        with ZipFile(archive, "w") as package:
            package.writestr("example/kbforge.yaml", config)
            link = ZipInfo("example/linked")
            link.create_system = 3
            link.external_attr = S_IFLNK << 16
            package.writestr(link, "../outside")
        with self.assertRaisesRegex(ValueError, "unsafe"):
            preview_restore(archive, root)
        self.assertFalse(root.exists())
