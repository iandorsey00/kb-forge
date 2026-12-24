"""Fictional migration package, fidelity and recovery checks."""

from io import BytesIO
import json
import os
from pathlib import Path
from shutil import which
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from kbforge.app import Handler
from kbforge.article_changes import JOURNAL
from kbforge.pdf import export_pdf, pdf_available
from kbforge.publishing import branded_article, export_html
from kbforge.renumber import id_operation
from kbforge.repository import Repository, initialize_collection, load_article, save_article, write_json
from kbforge.transfer import apply_transfer, load_approval, recover_transfer, save_preview, write_archive

PANDOC = which("pandoc")


@unittest.skipUnless(PANDOC, "Pandoc is required for transfer validation")
class TransferTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.source, self.destination = (self.collection(name, prefix) for name, prefix in (("intake", "INT"), ("out", "REF")))
        self.archive = self.root / "batch.zip"
        self.approval = self.root / "map.json"

    def collection(self, name, prefix):
        root = self.root / name
        initialize_collection(root, name, prefix, 5, "en-US")
        config = Repository(root).config
        config["languages"].append("zh-CN")
        config["templates"]["drawing"] = {"label": "Fictional drawing", "sections": [], "presentation": "original-pdf"}
        config["templates"]["reference"] = {"label": "Fictional reference", "sections": [], "presentation": "compact"}
        config["metadata_fields"] = {"source_revision_date": {"type": "string", "label": "Legacy source date"}}
        write_json(root / "kbforge.yaml", config)
        return Repository(root)

    def article(self, repo, key, *, language="en-US", title="Fictional reference", article_type="article", body="Fixture text.",
                metadata=None, asset=None):
        data = {"id": key, "title": title, "owner": "Fictional team", "author": "Fictional writer",
                "language": language, "type": article_type, "status": "draft", "revision": 2,
                "updated_on": "2024-11-12", **(metadata or {})}
        path = repo.article_path(key, language)
        path.parent.mkdir(exist_ok=True)
        save_article(path, data, body, raw_body=True)
        if asset:
            folder = path.parent / "assets"
            folder.mkdir(exist_ok=True)
            (folder / "original.pdf").write_bytes(asset)
        reservations = repo.reservations()
        reservations[key] = "2024-11-12"
        write_json(repo.path("registry", "ids.yaml"), reservations)
        return path

    def test_scale_transfer_retains_versions_and_destination_editions(self):
        old = self.article(self.destination, "REF-00007", metadata={"status": "published", "previous_ids": ["REF-00023"]})
        before = old.read_bytes()
        write_json(self.destination.path("registry", "ids.yaml"), {**self.destination.reservations(), "REF-00024": "2024-11-12"})
        for index in range(1, 133):
            key = f"INT-{index:05}"
            metadata = {}
            body = "Identical fixture title and body."
            if index <= 15:
                metadata["source_revision_date"] = "2024-12" if index == 1 else "2024-12-16"
            if index == 1:
                metadata["related"] = ["INT-00002"]
                metadata["legacy_title"] = "Earlier fictional title"
                body += "\n\n[Second](../INT-00002/en-US.md#result) and `../INT-00002/en-US.md`.\n"
            self.article(self.source, key, metadata=metadata, body=body,
                         language="zh-CN" if index in (3, 12, 57) else "en-US")
        self.assertEqual(write_archive(self.source, self.archive, set())["editions"], 132)
        plan = save_preview(self.destination, self.archive, self.approval)
        self.assertEqual(plan["id_map"]["INT-00001"], "REF-00025")
        self.assertEqual(plan["id_map"]["INT-00132"], "REF-00156")
        self.assertEqual(len(list(self.destination.scan())), 1)
        result = apply_transfer(self.destination, self.archive, load_approval(self.approval))
        self.assertEqual(result["status"], "committed")
        self.assertEqual(result, apply_transfer(self.destination, self.archive, plan))
        with self.assertRaisesRegex(ValueError, "already has a committed receipt"):
            save_preview(self.destination, self.archive, self.root / "duplicate.json")
        self.assertEqual(old.read_bytes(), before)
        incoming = [(path, meta, body) for path, meta, body, _ in self.destination.scan() if path != old]
        self.assertEqual(len(incoming), 132)
        self.assertEqual(sum(meta["language"] == "zh-CN" for _, meta, _ in incoming), 3)
        self.assertEqual(sum("source_revision_date" in meta for _, meta, _ in incoming), 15)
        self.assertTrue(all(meta["status"] == "draft" and meta["revision"] == 2 for _, meta, _ in incoming))
        _, first, body = incoming[0]
        self.assertEqual((first["source_id"], first["related"], first["source_revision_date"], first["legacy_title"]),
                         ("INT-00001", ["REF-00026"], "2024-12", "Earlier fictional title"))
        self.assertIn("[Second](../REF-00026/en-US.md#result)", body)
        self.assertIn("`../INT-00002/en-US.md`", body)
        self.assertEqual(first["updated_on"], "2024-11-12")
        self.assertEqual(first["author"], "Fictional writer")

    def test_transfer_stale_approval_lock_and_interrupted_recovery(self):
        self.article(self.source, "INT-00001")
        self.article(self.source, "INT-00002")
        write_archive(self.source, self.archive, set())
        stale = save_preview(self.destination, self.archive, self.approval)
        with id_operation(self.destination):
            with self.assertRaisesRegex(ValueError, "collection write is active"):
                apply_transfer(self.destination, self.archive, stale)
        self.destination.reserve_id()
        with self.assertRaisesRegex(ValueError, "changed after preview"):
            apply_transfer(self.destination, self.archive, stale)
        self.assertFalse(list(self.destination.scan()))
        new_path = self.root / "reviewed.json"
        approved = save_preview(self.destination, self.archive, new_path)
        code = """
import os, sys
from pathlib import Path
from unittest.mock import patch
from kbforge.transfer import apply_transfer, load_approval
from kbforge.repository import Repository
from kbforge.article_changes import JOURNAL
replace = os.replace
def crash(source, destination):
    replace(source, destination)
    if Path(source).parent.name == JOURNAL and Path(destination).suffix == ".md":
        os._exit(73)
repo, archive, approval = map(Path, sys.argv[1:])
with patch("kbforge.article_changes.os.replace", crash):
    apply_transfer(Repository(repo), archive, load_approval(approval))
"""
        child = subprocess.run([sys.executable, "-B", "-c", code, str(self.destination.root),
                                str(self.archive), str(new_path)], capture_output=True, timeout=60)
        self.assertEqual(child.returncode, 73, child.stderr.decode(errors="replace"))
        self.assertTrue(self.destination.path("registry", JOURNAL).is_dir())
        with self.assertRaisesRegex(ValueError, "requires recovery"):
            apply_transfer(self.destination, self.archive, approved)
        self.assertTrue(recover_transfer(self.destination, approved))
        self.assertFalse(list(self.destination.scan()))
        self.assertEqual(list(self.destination.reservations()), ["REF-00001"])
        self.assertEqual(apply_transfer(self.destination, self.archive, approved)["plan"]["id_map"], approved["id_map"])

    def test_fingerprint_and_template_mismatch_prevent_writes(self):
        self.article(self.source, "INT-00001", article_type="reference")
        write_archive(self.source, self.archive, set())
        config = self.destination.config
        config["templates"]["reference"]["presentation"] = "article"
        write_json(self.destination.path("kbforge.yaml"), config)
        with self.assertRaisesRegex(ValueError, "template capabilities differ"):
            save_preview(self.destination, self.archive, self.approval)
        with ZipFile(self.archive, "a") as archive:
            archive.writestr("markdown/INT-00001/assets/unverified.png", b"Fictional invalid image")
        with self.assertRaisesRegex(ValueError, "file digests do not match"):
            save_preview(self.destination, self.archive, self.approval)
        self.assertFalse(list(self.destination.scan()))

    def test_blocked_file_rename_rolls_back_the_entire_batch(self):
        self.article(self.source, "INT-00001")
        self.article(self.source, "INT-00002")
        write_archive(self.source, self.archive, set())
        plan = save_preview(self.destination, self.archive, self.approval)
        replace = os.replace

        def blocked(source, target):
            target = Path(target)
            if Path(source).parent.name == JOURNAL and target.parent.name == "REF-00002":
                if sys.platform == "win32":
                    with Path(source).open("rb"):
                        return replace(source, target)
                raise PermissionError("Fictional file locked by another process.")
            return replace(source, target)

        with patch("kbforge.article_changes.os.replace", side_effect=blocked):
            with self.assertRaises(PermissionError):
                apply_transfer(self.destination, self.archive, plan)
        self.assertEqual(list(self.destination.path("articles").iterdir()), [])
        self.assertEqual(self.destination.reservations(), {})
        self.assertFalse(self.destination.path("registry", JOURNAL).exists())
        self.assertEqual(apply_transfer(self.destination, self.archive, plan)["plan"]["id_map"], plan["id_map"])

    def test_legacy_digest_and_bilingual_source_relationship(self):
        from kbforge.package import export_packages
        from kbforge.transfer import archive_hash

        self.article(self.source, "INT-00001")
        self.article(self.source, "INT-00001", language="zh-CN",
                     metadata={"translation_of": "en-US", "source_revision": 2})
        export_packages(self.source, self.archive)
        wrapped = self.root / "wrapped.zip"
        with ZipFile(self.archive) as original, ZipFile(wrapped, "w") as archive:
            archive.writestr("Fictional batch/", b"")
            archive.writestr("Fictional batch/markdown/", b"")
            for name in original.namelist():
                archive.writestr("Fictional batch/" + name, original.read(name))
        with self.assertRaisesRegex(ValueError, "manifest missing"):
            save_preview(self.destination, self.archive, self.approval)
        source_digest = archive_hash(wrapped)
        plan = save_preview(self.destination, wrapped, self.approval, source_digest)
        apply_transfer(self.destination, wrapped, plan, legacy_digest=source_digest)
        translated, _ = load_article(self.destination.article_path("REF-00001", "zh-CN"))
        self.assertEqual((translated["translation_of"], translated["source_revision"]), ("en-US", 2))

    def test_verified_legacy_staging_metadata_is_ignored(self):
        from kbforge.package import export_packages
        from kbforge.transfer import archive_hash
        from test_source_catalog import vector_pdf

        self.article(self.source, "INT-00001", article_type="drawing", asset=vector_pdf(),
                     metadata={"original_pdf": "original.pdf"})
        export_packages(self.source, self.archive)
        supplemental = "KBForge-Transfer.json"
        metadata = json.dumps({"id_map": {"INT-00001": "REF-99999"}, "files": {}, "articles": 0})
        legacy = self.root / "fictional-staging.zip"
        with ZipFile(self.archive) as package, ZipFile(legacy, "w") as archive:
            archive.writestr(supplemental, metadata)
            for name in package.namelist():
                archive.writestr(name, package.read(name))

        with self.assertRaisesRegex(ValueError, "differs from the verified digest"):
            save_preview(self.destination, legacy, self.approval, "0" * 64)
        with self.assertRaisesRegex(ValueError, "Unexpected transfer entry"):
            save_preview(self.destination, legacy, self.approval)
        plan = save_preview(self.destination, legacy, self.approval, archive_hash(legacy))
        self.assertEqual((plan["articles"], plan["editions"], plan["id_map"]), (1, 1, {"INT-00001": "REF-00001"}))
        self.assertFalse(list(self.destination.scan()))

        with ZipFile(legacy, "a") as archive:
            archive.writestr("fictional-extra.json", "{}")
        with self.assertRaisesRegex(ValueError, "Unexpected transfer entry: fictional-extra.json"):
            save_preview(self.destination, legacy, self.root / "extra.json", archive_hash(legacy))

        modern = self.root / "verified-transfer.zip"
        write_archive(self.source, modern, set())
        with ZipFile(modern, "a") as archive:
            archive.writestr(supplemental, metadata)
        with self.assertRaisesRegex(ValueError, "Unexpected transfer entry: KBForge-Transfer.json"):
            save_preview(self.destination, modern, self.root / "modern.json", archive_hash(modern))

    @unittest.skipUnless(pdf_available() and which("pdftoppm") and which("pdfinfo"), "PDF libraries and Poppler are required")
    def test_original_drawing_preview_and_static_pdf_retain_bytes(self):
        from test_source_catalog import vector_pdf

        drawing = vector_pdf()
        self.article(self.source, "INT-00001", language="zh-CN", title="虚构图纸", article_type="drawing", asset=drawing,
                     metadata={"original_pdf": "original.pdf", "cover_note": "虚构封面注释", "source_revision_date": "2024"})
        write_archive(self.source, self.archive, set())
        plan = save_preview(self.destination, self.archive, self.approval)
        apply_transfer(self.destination, self.archive, plan)
        path = self.destination.article_path("REF-00001", "zh-CN")
        self.assertEqual(export_pdf(self.destination, path), drawing)
        with patch("kbforge.pdf.pdf_available", return_value=False):
            self.assertEqual(export_pdf(self.destination, path), drawing)
        article = branded_article(self.destination, path)
        self.assertIn("data-image-viewer", article)
        self.assertIn("data:image/png", article)
        self.assertIn("虚构封面注释", article)
        metadata, body = load_article(path)
        save_article(path, {**metadata, "status": "published"}, body, raw_body=True)
        output = self.root / "site"
        export_html(self.destination, output)
        page = output / "articles" / "REF-00001" / "zh-CN.html"
        self.assertEqual(page.with_suffix(".pdf").read_bytes(), drawing)
        html = page.read_text(encoding="utf-8")
        self.assertIn("data-image-viewer", html)
        self.assertIn("Hand tool", html)
        self.assertIn('>下载原始 PDF</a>', html)
        self.assertNotIn('<p><a href="zh-CN.pdf">原始 PDF</a></p>', html)

    @unittest.skipUnless(pdf_available(), "PDF libraries are required")
    def test_compact_references_preserve_meaningful_content_and_symbols(self):
        from pypdf import PdfReader

        body = ("## Contents\n\n- [Results](#results)\n\n## Results\n\n"
                "| Reading | Status |\n|---|---|\n| 12 V | Ready |\n\n"
                "![Fictional terminal](assets/terminal.png)\n\nFigure 1\n\n"
                "Caption: probe the fictional blue terminal.\n\nSymbols: ① ☒\n")
        path = self.article(self.source, "INT-00001", article_type="reference", body=body,
                            metadata={"cover_note": "Fictional reference note"})
        asset = path.parent / "assets" / "terminal.png"
        asset.parent.mkdir()
        asset.write_bytes((Path(__file__).resolve().parents[1] /
                           "example/articles/FIELD-000001/assets/input-selector.png").read_bytes())
        html = branded_article(self.source, path)
        self.assertIn('href="#results"', html)
        self.assertIn("<table>", html)
        self.assertNotIn("<p>Figure 1</p>", html)
        self.assertIn("probe the fictional blue terminal", html)
        pdf = PdfReader(BytesIO(export_pdf(self.source, path)))
        text = "".join(page.extract_text() for page in pdf.pages)
        self.assertEqual(len(pdf.pages), 1)
        self.assertIn("① ☒", text)
        self.assertIn("Fictional reference note", text)
