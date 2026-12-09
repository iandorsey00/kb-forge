"""Regression tests for staged import and portable article lifecycle changes."""

from concurrent.futures import ThreadPoolExecutor
from importlib.util import find_spec
from io import BytesIO
from pathlib import Path
import json
import os
import shutil
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile, ZipInfo

from kbforge.authoring_spec import authoring_spec
from kbforge.diagrams import diagram_prefix, diagram_status
from kbforge.backup import backup_collections
from kbforge.importing import inspect_import, install_import, load_sources
from kbforge.lifecycle import apply_lifecycle, lifecycle_preview
from kbforge.package import export_packages
from kbforge.pdf import pdf_available
from kbforge.site_release import publish_site
from kbforge.repository import Repository, load_article, save_article, write_json

EXAMPLE = Path(__file__).resolve().parents[1] / "example"
BODY = "\n## Purpose\n\nCheck a fictional optical counter.\n\n## Steps\n\nRecord the display state.\n"


def markdown(*, title="Check optical counter", body=BODY, metadata=None):
    meta = {"id": "$next_number", "title": title, "owner": "Documentation team",
            "language": "en-US", "type": "procedure", "review_on": "2099-12-01"}
    return ("---\n" + json.dumps({**meta, **(metadata or {})}) + "\n---\n" + body).encode("utf-8")


def zip_bytes(*entries):
    stream = BytesIO()
    with ZipFile(stream, "w") as archive:
        for name, data in entries:
            archive.writestr(name, data)
    return stream.getvalue()


class ImportLifecycleTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        collection = self.root / "collection"
        shutil.copytree(EXAMPLE, collection)
        self.repo = Repository(collection)

    def load(self, data=None, name="counter.md"):
        return next(iter(load_sources(filename=name, data=data or markdown()).values()))

    def preview(self, source, **options):
        with TemporaryDirectory(dir=self.root) as temporary:
            return inspect_import(self.repo, source, Path(temporary), **options)

    def test_cancelled_preview_and_failed_confirmation_do_not_change_files(self):
        source = self.load(markdown(body=BODY + "\n![Missing](assets/missing.svg)\n"))
        original = self.repo.reservations()
        plan = self.preview(source)
        self.assertEqual(plan.article_id, "FIELD-000005")
        self.assertTrue(any(level == "Error" and "missing.svg" in message for level, _, message in plan.findings))
        with self.assertRaisesRegex(ValueError, "failed validation"):
            install_import(self.repo, source, expected=plan.signature)
        self.assertEqual(self.repo.reservations(), original)
        self.assertFalse(self.repo.path("articles", plan.article_id).exists())
        self.assertFalse(self.repo.path("registry", "imports.json").exists())

    def test_defaults_duplicates_replay_and_concurrent_allocation(self):
        source = self.load()
        seen = self.preview(source)
        self.assertTrue(seen.permitted())
        self.assertNotIn(seen.article_id, self.repo.reservations())
        def run():
            try:
                return install_import(self.repo, source, expected=seen.signature).article_id
            except ValueError:
                return None
        with ThreadPoolExecutor(max_workers=2) as workers:
            results = list(workers.map(lambda _: run(), range(2)))
        self.assertEqual(results.count("FIELD-000005"), 1)
        self.assertEqual(results.count(None), 1)
        installed = self.repo.article_path("FIELD-000005", "en-US")
        metadata, _ = load_article(installed)
        self.assertEqual((metadata["status"], metadata["revision"]), ("draft", 1))
        again = self.preview(source)
        self.assertTrue(any("Exact Markdown" in reason for _, reasons in again.duplicates for reason in reasons))
        self.assertTrue(any("Previously imported" in reason for _, reasons in again.duplicates for reason in reasons))
        with self.assertRaisesRegex(ValueError, "duplicate"):
            install_import(self.repo, source)
        separate = install_import(self.repo, source, expected=again.signature, separate=True)
        self.assertEqual(separate.article_id, "FIELD-000006")

    @unittest.skipUnless(find_spec("yaml"), "Install optional YAML import support.")
    def test_yaml_template_mapping_and_custom_metadata(self):
        config = self.repo.config
        config["templates"] = {"procedure": config["templates"]["procedure"]}
        config["metadata_fields"] = {"verified": {"type": "boolean"}, "station": {"type": "integer"}}
        write_json(self.repo.path("kbforge.yaml"), config)
        self.repo = Repository(self.repo.root)
        yaml = b"""---
id: $next_number
language: en-US
title: Extra counter
owner: Documentation team
type: external
review_on: 2099-12-01
verified: true
station: 7
tags: [counter, sample]
---
"""
        source = self.load(yaml + BODY.encode())
        plan = self.preview(source)
        self.assertTrue(plan.permitted())
        self.assertTrue(any("Proposed document type" in message for _, _, message in plan.findings))
        plan = install_import(self.repo, source, expected=plan.signature)
        metadata, _ = load_article(self.repo.article_path(plan.article_id, "en-US"))
        self.assertEqual((metadata["type"], metadata["verified"], metadata["station"]), ("procedure", True, 7))
        for malformed in (b"title: one\ntitle: two", b"title: &x a\nother: *x",
                          b"title: !!python/object/apply:os.system [invalid]"):
            with self.subTest(malformed=malformed), self.assertRaises(ValueError):
                self.load(b"---\n" + malformed + b"\n---\n")
    def test_archive_traversal_links_and_corruption_are_rejected(self):
        link = ZipInfo("assets/linked.svg")
        link.create_system = 3
        link.external_attr = 0o120777 << 16
        for other in (("../escape.md", b"bad"), ("script.exe", b"bad"), (link, b"link"),
                      ("assets/CON.png", b"bad")):
            with self.subTest(other=other), self.assertRaises(ValueError):
                self.load(zip_bytes(("en-US.md", markdown()), other), "sample.zip")
        corrupt = zip_bytes(("en-US.md", markdown())).replace(b"Check optical", b"Break optical")
        with self.assertRaisesRegex(ValueError, "verified"):
            self.load(corrupt, "sample.zip")

    def test_portable_export_preserves_translations_and_updates_snapshot(self):
        archive = self.root / "original.zip"
        export_packages(self.repo, archive, article_id="FIELD-000001", include_pdfs=pdf_available())
        imported = load_sources(archive)["FIELD-000001"]
        preview = self.preview(imported)
        plan = install_import(self.repo, imported, expected=preview.signature, separate=True)
        saved = self.repo.article_path(plan.article_id, "en-US")
        translated = self.repo.article_path(plan.article_id, "zh-CN")
        old = saved.read_bytes()
        preserved = translated.read_bytes()
        translation_meta, translation_body = load_article(translated)
        translation_meta.pop("source_revision")
        without_source_revision = chr(10).join(
            ("---", json.dumps(translation_meta), "---", translation_body)
        ).encode("utf-8")
        translation = self.load(without_source_revision, "zh-CN.md")
        self.assertTrue(install_import(self.repo, translation, mode="update", target=plan.article_id).unchanged)
        unchanged = self.load(old, "en-US.md")
        result = install_import(self.repo, unchanged, mode="update", target=plan.article_id)
        self.assertTrue(result.unchanged)
        self.assertFalse(self.repo.path("history").exists())
        replacement = self.load(old + b"\nSmall synthetic change.\n", "en-US.md")
        update = self.preview(replacement, mode="update", target=plan.article_id)
        with patch("kbforge.importing.write_json", side_effect=OSError("test write failure")):
            with self.assertRaisesRegex(OSError, "test write failure"):
                install_import(self.repo, replacement, expected=update.signature, mode="update", target=plan.article_id)
        self.assertEqual(saved.read_bytes(), old)
        result = install_import(self.repo, replacement, expected=update.signature, mode="update", target=plan.article_id)
        self.assertFalse(result.unchanged)
        self.assertEqual(load_article(saved)[0]["revision"], 2)
        self.assertEqual(translated.read_bytes(), preserved)
        self.assertEqual(load_article(translated)[0]["source_revision"], 1)
        snapshots = list(self.repo.path("history", "imports", plan.article_id).glob("*/en-US.md"))
        self.assertEqual([file.read_bytes() for file in snapshots], [old])

    def test_intervening_edits_block_update_and_keep_recovery_state(self):
        article_id = "FIELD-000001"
        selected = self.repo.article_path(article_id, "en-US")
        translation = self.repo.article_path(article_id, "zh-CN")
        source = self.load(selected.read_bytes() + b"\nIncoming correction.\n", "en-US.md")
        mode = {"mode": "update", "target": article_id}
        initial = self.preview(source, **mode)
        original_registry = self.repo.reservations()
        changed_translation = translation.read_bytes() + b"\nIntervening translation edit.\n"
        translation.write_bytes(changed_translation)
        with self.assertRaisesRegex(ValueError, "after this preview was generated. No changes were applied"):
            install_import(self.repo, source, expected=initial.signature,
                           expected_destination=initial.destination_fingerprint, **mode)
        original_edition = selected.read_bytes()
        self.assertEqual(translation.read_bytes(), changed_translation)
        self.assertFalse(self.repo.path("history", "imports", article_id).exists())
        self.assertFalse(self.repo.path("registry", "imports.json").exists())
        self.assertEqual(self.repo.reservations(), original_registry)

        refreshed = self.preview(source, **mode)
        intervening_edition = original_edition + b"\nExternal edit during validation.\n"

        def mutate_after_validation(*args, **kwargs):
            plan = inspect_import(*args, **kwargs)
            selected.write_bytes(intervening_edition)
            return plan

        with patch("kbforge.importing.inspect_import", side_effect=mutate_after_validation):
            with self.assertRaisesRegex(ValueError, "saved article or its assets changed"):
                install_import(self.repo, source, expected=refreshed.signature, **mode)
        self.assertEqual(selected.read_bytes(), intervening_edition)
        self.assertFalse(list(self.repo.path("history", "imports", article_id).glob("*/en-US.md")))
        self.assertFalse(self.repo.path("registry", "imports.json").exists())

        refreshed = self.preview(source, **mode)
        install_import(self.repo, source, expected=refreshed.signature, **mode)
        snapshots = self.repo.path("history", "imports", article_id)
        self.assertEqual([path.read_bytes() for path in snapshots.glob("*/en-US.md")], [intervening_edition])
        self.assertEqual(translation.read_bytes(), changed_translation)

    def test_no_old_id_reuse_trash_restore_and_reassign(self):
        article_id = "FIELD-000002"
        preview = lifecycle_preview(self.repo, article_id, "trash")
        self.assertTrue(preview["incoming"])
        data = self.repo.article_path(article_id, "en-US").read_bytes()
        incoming = self.repo.article_path("FIELD-000001", "en-US").read_bytes()
        with self.assertRaisesRegex(ValueError, "changed"):
            apply_lifecycle(self.repo, article_id, "trash", "stale")
        apply_lifecycle(self.repo, article_id, "trash", preview["signature"])
        self.assertNotIn(article_id, {path.parent.name for path, *_ in self.repo.scan()})
        self.assertEqual(self.repo.article_path("FIELD-000001", "en-US").read_bytes(), incoming)
        archive = self.root / "backup.zip"
        backup_collections(self.repo.root, archive)
        with ZipFile(archive) as backup:
            self.assertEqual(backup.read(f"collection/trash/{article_id}/article/en-US.md"), data)
        restore = lifecycle_preview(self.repo, article_id, "restore")
        apply_lifecycle(self.repo, article_id, "restore", restore["signature"])
        self.assertEqual(self.repo.article_path(article_id, "en-US").read_bytes(), data)
        change = lifecycle_preview(self.repo, article_id, "reassign")
        new = apply_lifecycle(self.repo, article_id, "reassign", change["signature"])
        self.assertEqual(new, "FIELD-000005")
        metadata, _ = load_article(self.repo.article_path(new, "en-US"))
        self.assertIn(article_id, metadata["previous_ids"])
        self.assertEqual(metadata["revision"], 1)
        self.assertIn(new.encode(), self.repo.article_path("FIELD-000001", "en-US").read_bytes())
        for action in ("retire", "trash", "delete"):
            confirm = lifecycle_preview(self.repo, new, action)
            apply_lifecycle(self.repo, new, action, confirm["signature"])
        self.assertIn(article_id, self.repo.reservations())
        self.assertIn(new, self.repo.reservations())
        self.assertEqual(self.repo.next_id(), "FIELD-000006")

    def test_restored_collection_contains_update_snapshot_and_trash(self):
        original = self.repo.article_path("FIELD-000001", "en-US").read_bytes()
        source = self.load(original + b"\nRevised synthetic instructions.\n", "en-US.md")
        plan = self.preview(source, mode="update", target="FIELD-000001")
        install_import(self.repo, source, expected=plan.signature, mode="update", target="FIELD-000001")
        preview = lifecycle_preview(self.repo, "FIELD-000003", "trash")
        apply_lifecycle(self.repo, "FIELD-000003", "trash", preview["signature"])
        archive = self.root / "recovery.zip"
        backup_collections(self.repo.root, archive)
        with ZipFile(archive) as saved:
            saved.extractall(self.root / "restored")
        restored = Repository(self.root / "restored" / self.repo.root.name)
        snapshots = restored.path("history", "imports", "FIELD-000001")
        self.assertEqual([file.read_bytes() for file in snapshots.glob("*/en-US.md")], [original])
        preview = lifecycle_preview(restored, "FIELD-000003", "restore")
        apply_lifecycle(restored, "FIELD-000003", "restore", preview["signature"])
        self.assertTrue(restored.article_path("FIELD-000003", "zh-CN").exists())
        self.assertIn("FIELD-000003", restored.reservations())

    def test_authoring_spec_example_and_scope(self):
        self.repo.config["unrelated_private_setting"] = "not in the specification"
        text = authoring_spec(self.repo)
        self.assertIn("v1", text)
        self.assertIn("$next_number", text)
        self.assertIn("编写规范", authoring_spec(self.repo, "zh-CN"))
        self.assertNotIn("unrelated_private_setting", text)
        self.assertNotIn("Restore a room display", text)
        fence = chr(96) * 3
        example = text.split(fence + "markdown\n")[1].split(fence)[0]
        self.assertTrue(self.preview(self.load(example.encode())).permitted())


    def test_existing_publication_is_retained_until_republished(self):
        target = self.root / "published"
        self.repo.config["publication_destinations"] = {"reference": str(target)}
        _, release, _ = publish_site(self.repo, "reference", include_pdfs=False, include_api=True, apply=True)
        old = target / "releases" / release
        catalog = json.loads((old / "api/v1/catalog.json").read_text(encoding="utf-8"))
        document = next(edition for edition in catalog["articles"] if edition["id"] == "FIELD-000003")
        self.assertEqual(document["title"], "中国区会议室设备交接")
        preview = lifecycle_preview(self.repo, "FIELD-000003", "trash")
        self.assertEqual(preview["publications"], ["reference"])
        apply_lifecycle(self.repo, "FIELD-000003", "trash", preview["signature"])
        self.assertTrue((old / "articles/FIELD-000003/zh-CN.html").is_file())
        _, next_release, _ = publish_site(self.repo, "reference", include_pdfs=False, include_api=True, apply=True)
        active = target / "releases" / next_release
        catalog = json.loads((active / "api/v1/catalog.json").read_text(encoding="utf-8"))
        self.assertNotIn("FIELD-000003", {edition["id"] for edition in catalog["articles"]})

    def test_persistent_diagram_config_and_missing_renderer(self):
        settings = self.root / "local-diagrams.json"
        prefix = self.root / "dependencies"
        write_json(settings, {"dependencies": str(prefix), "chrome": str(self.root / "no-chrome")})
        with patch.dict(os.environ, {"KBFORGE_DIAGRAM_CONFIG": str(settings)}, clear=True):
            self.assertEqual(diagram_prefix(), prefix.resolve())
            status = diagram_status(smoke=True)
            self.assertIn("Install", status["Chrome / Chromium"])
            self.assertIn("requires Node.js", status["Mermaid rendering"])
            self.assertIn("Ready", status["SVG in HTML"])
        with patch.dict(os.environ, {"KBFORGE_DIAGRAM_CONFIG": str(settings),
                                     "KBFORGE_DIAGRAM_DEPS": str(self.root)}, clear=True):
            self.assertEqual(diagram_prefix(), self.root.resolve())

    def test_import_recommendation_requires_unambiguous_strong_evidence(self):
        from hashlib import sha256
        from kbforge.importing import match_duplicates, recommended_matches

        first = self.repo.article_path("FIELD-000001", "en-US")
        metadata, body = load_article(first)
        save_article(first, {**metadata, "previous_ids": ["FIELD-900001"]}, body, raw_body=True)
        incoming = {"en-US": (metadata, body)}
        fingerprint = sha256(b"synthetic source").hexdigest()
        legacy = match_duplicates(self.repo, incoming, {}, "FIELD-900001", fingerprint,
                                  {fingerprint: ["FIELD-900001"]})
        [(target, reasons)] = list(recommended_matches(legacy))
        self.assertEqual(target, "FIELD-000001")
        self.assertIn("Previous article ID", reasons)
        self.assertIn("Previously imported from this source", reasons)

        ambiguous = match_duplicates(self.repo, incoming, {}, "FIELD-000002", fingerprint, {})
        self.assertEqual({target for target, _ in recommended_matches(ambiguous)}, {"FIELD-000001", "FIELD-000002"})
