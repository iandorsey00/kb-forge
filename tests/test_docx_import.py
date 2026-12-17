"""Exercise conversion limits, saved reviews and crash-safe confirmation."""

from hashlib import sha256
from io import BytesIO
from pathlib import Path
from subprocess import Popen, run
import base64
import os
import sys
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic, sleep
import unittest
from unittest.mock import patch
from zipfile import ZIP_DEFLATED, ZipFile

from kbforge.docx import ConversionCancelled, convert_docx, converter_path, package_media, pandoc_output
from kbforge.docx_batches import DocxBatch
from kbforge.importing import (Source, confirmation_record, import_receipts, inspect_import, install_import,
                               load_sources, recover_import_confirmation)
from kbforge.repository import Repository, initialize_collection, load_article

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "docx" / "fictional-station.md"
PANDOC = converter_path()
PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/"
                       "x8AAwMCAO+a3b8AAAAASUVORK5CYII=")
RELS = 'http://schemas.openxmlformats.org/package/2006/relationships'
TYPE = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships/'


def fictional_docx(path, *, title="Meridian-7 fictional status station"):
    (path.parent / "panel.png").write_bytes(PNG)
    text = FIXTURE.read_text(encoding="utf-8").replace("Meridian-7 fictional status station", title)
    run([PANDOC, "-f", "gfm+attributes", "-t", "docx", f"--resource-path={path.parent}", "-o", str(path)],
        input=text.encode("utf-8"), cwd=path.parent, check=True, capture_output=True, timeout=15)
    return path


def inject_entries(source, target, changes):
    with ZipFile(source) as initial, ZipFile(target, "w", ZIP_DEFLATED) as modified:
        for name in initial.namelist():
            if name not in changes:
                modified.writestr(name, initial.read(name))
        for name, data in changes.items():
            modified.writestr(name, data)
    return target


class BatchTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.collection = self.root / "collection"
        self.profile = self.root / "staging"
        initialize_collection(self.collection, "Fictional Migration", "DOC", 4, "en-US")
        self.repo = Repository(self.collection)
        self.batch = DocxBatch(self.collection, self.profile)

    def wait(self, description, condition):
        deadline = monotonic() + 20
        while monotonic() < deadline:
            if condition():
                return
            sleep(0.015)
        self.fail(description)

    @unittest.skipUnless(PANDOC, "DOCX conversion uses optional local Pandoc.")
    def test_bilingual_media_table_and_offline_conversion(self):
        path = fictional_docx(self.root / "fictional.docx")
        with patch.dict(os.environ, {"HTTP_PROXY": "http://127.0.0.1:1", "HTTPS_PROXY": "http://127.0.0.1:1",
                                     "http_proxy": "http://127.0.0.1:1", "https_proxy": "http://127.0.0.1:1"}):
            source, warnings = convert_docx(path, path.name, program=PANDOC, cancelled=lambda: False)
        name, = source.assets
        self.assertEqual(source.assets[name], PNG)
        text = source.editions["source.md"].decode("utf-8")
        for value in ("# Meridian-7", "## Procedure", "1.  Check", "**blue indicator**",
                      "*display state*", "检查虚构光学状态台", "| Indicator", "黄色", "等待",
                      f"assets/{name}", "Fictional signal panel", "https://example.invalid/meridian"):
            self.assertIn(value, text)
        self.assertTrue(any("page layout" in warning for warning in warnings))
        self.assertNotIn("media/", text)
        self.assertIn('width="192px"', text)
        self.assertNotIn("height=", text)

    @unittest.skipUnless(PANDOC, "DOCX conversion uses optional local Pandoc.")
    def test_bounds_unsafe_relationships_and_malformed_document(self):
        original = fictional_docx(self.root / "fictional.docx")
        external = (f'<Relationships xmlns="{RELS}"><Relationship Id="rId1" Type="{TYPE}image" '
                    'Target="https://example.invalid/panel.png" TargetMode="External"/></Relationships>')
        traversal = (f'<Relationships xmlns="{RELS}"><Relationship Id="rId1" Type="{TYPE}image" '
                     'Target="../../panel.png"/></Relationships>')
        cases = [
            ({"../outside.xml": b"<stub/>"}, "unsafe"),
            ({"word/document.xml": b"<!DOCTYPE w><w/>"}, "entities"),
            ({"word/document.xml": b"<broken>"}, "verified"),
            ({"word/_rels/document.xml.rels": external}, "external resource"),
            ({"word/_rels/document.xml.rels": traversal}, "outside the package"),
            ({f"extra/item-{i}.xml": b"<empty/>" for i in range(256)}, "package limit"),
        ]
        for index, (entries, message) in enumerate(cases):
            with self.subTest(message=message):
                altered = inject_entries(original, self.root / f"invalid-{index}.docx", entries)
                with self.assertRaisesRegex(ValueError, message):
                    package_media(altered, BytesIO(), lambda: None)
        with patch("kbforge.docx.MAX_EXPANDED", 128):
            with self.assertRaisesRegex(ValueError, "package limit"):
                package_media(original, BytesIO(), lambda: None)
        with patch("kbforge.docx.MAX_MARKDOWN", 32):
            with self.assertRaisesRegex(ValueError, "output limit"):
                convert_docx(original, original.name, program=PANDOC, cancelled=lambda: False)

    def test_missing_converter_and_file_limits_leave_staging_available(self):
        self.batch.upload("example.docx", b"synthetic")
        batch_id = self.batch.load()["id"]
        with patch("kbforge.docx_batches.converter_path", return_value=None):
            with self.assertRaisesRegex(ValueError, "Pandoc is unavailable"):
                self.batch.start(batch_id)
        for filename in ("../escape.docx", "example.pdf", "path\\escape.docx"):
            with self.assertRaises(ValueError):
                self.batch.upload(filename, b"synthetic")
        with patch("kbforge.docx_batches.MAX_SOURCE", 8):
            with self.assertRaisesRegex(ValueError, "16 MiB"):
                self.batch.upload("other.docx", b"123456789")
        with patch("kbforge.docx_batches.MAX_FILES", 1):
            with self.assertRaisesRegex(ValueError, "10 files"):
                self.batch.upload("other.docx", b"other")
        self.assertIn("already", self.batch.upload("copy.docx", b"synthetic"))
        self.assertEqual(len(self.batch.load()["items"]), 1)
        self.assertFalse(self.repo.reservations())

    def test_one_worker_cancel_pending_work_and_retry_only_selected_file(self):
        original = b"fictional one"
        second = b"fictional two"
        third = b"fictional three"
        first_key, second_key, third_key = [sha256(data).hexdigest() for data in (original, second, third)]
        names = []
        arrives = Event()
        draft = next(iter(load_sources(filename="proposal.md", data=b"# Fictional proposal").values()))

        def convert(_, filename, *, program, cancelled):
            names.append(filename)
            if filename == "second.docx" and names.count(filename) == 1:
                arrives.set()
                deadline = monotonic() + 8
                while monotonic() < deadline and not cancelled():
                    sleep(0.01)
                if cancelled():
                    raise ConversionCancelled
                raise ValueError("Cancellation did not arrive.")
            return draft, []

        for filename, data in zip(("first.docx", "second.docx", "third.docx"), (original, second, third)):
            self.batch.upload(filename, data)
        batch_id = self.batch.load()["id"]
        distinct = DocxBatch(self.root / "different-collection", self.profile)
        distinct.upload("distinct.docx", original)
        with patch("kbforge.docx_batches.converter_path", return_value="test-converter"), patch(
                "kbforge.docx_batches.convert_docx", side_effect=convert):
            self.batch.start(batch_id)
            self.assertTrue(arrives.wait(10))
            with self.assertRaisesRegex(ValueError, "already running"):
                distinct.start(distinct.load()["id"])
            self.batch.cancel(batch_id)
            self.wait("cancelled batch never stopped", lambda: not self.batch.converting())
            reopened = DocxBatch(self.collection, self.profile)
            items = reopened.load()["items"]
            self.assertEqual([items[key]["state"] for key in (first_key, second_key, third_key)],
                             ["ready", "cancelled", "cancelled"])
            reopened.start(batch_id, second_key)
            self.wait("selected retry never stopped", lambda: not reopened.converting())
        self.assertEqual(names, ["first.docx", "second.docx", "second.docx"])
        self.assertEqual(self.batch.load()["items"][third_key]["state"], "cancelled")
        self.assertFalse(self.repo.reservations())

    @unittest.skipUnless(PANDOC, "DOCX conversion uses optional local Pandoc.")
    def test_failed_file_does_not_stop_review_and_restart_keeps_saved_edits(self):
        path = fictional_docx(self.root / "fictional.docx")
        self.batch.upload("invalid.docx", b"Not a DOCX")
        self.batch.upload(path.name, path.read_bytes())
        key = sha256(path.read_bytes()).hexdigest()
        batch_id = self.batch.load()["id"]
        self.batch.start(batch_id)
        self.wait("batch did not finish", lambda: not self.batch.converting())
        batch = self.batch.select(batch_id, key)
        self.assertEqual(batch["items"][key]["state"], "ready")
        self.assertIn("failed", [item["state"] for item in batch["items"].values()])
        self.assertIn("source.md", self.batch.source(batch, key).editions)
        review = {"generation": "test", "options": {"corrections": {"source.md": [{"title": "Review title"}, "Saved Markdown"]}}}
        self.batch.save_review(batch_id, key, "", review)
        reopened = DocxBatch(self.collection, self.profile)
        self.assertEqual(reopened.load()["selected"], key)
        self.assertEqual(reopened.review(batch, key), review)
        with self.assertRaisesRegex(ValueError, "another tab"):
            reopened.save_review(batch_id, key, "", {})
        self.assertFalse(self.repo.reservations())

    def test_interrupted_conversion_is_available_for_retry(self):
        self.batch.upload("fictional.docx", b"fictional")
        batch = self.batch.load()
        key, = batch["items"]
        batch["items"][key]["state"] = "running"
        self.batch.save(batch)
        reopened = DocxBatch(self.collection, self.profile)
        self.assertEqual(reopened.mark_interrupted()["items"][key]["state"], "interrupted")
        self.assertFalse(self.repo.reservations())

    def test_running_converter_is_terminated_when_cancelled(self):
        processes = []

        def start(_, **kwargs):
            process = Popen([sys.executable, "-c", "from time import sleep; sleep(30)"], **kwargs)
            processes.append(process)
            return process

        def check():
            if processes:
                raise ConversionCancelled

        with patch("kbforge.docx.subprocess.Popen", side_effect=start):
            with (self.root / "input").open("w+b") as source:
                with self.assertRaises(ConversionCancelled):
                    pandoc_output("test-converter", [], source, 1024, check)
        process, = processes
        self.assertIsNotNone(process.poll())

    def proposal(self, body):
        return next(iter(load_sources(filename="en-US.md", data=(
            b'---\n{"title":"Fictional optical rack","language":"en-US",'
            b'"type":"article","owner":"Fictional Lab"}\n---\n' + body)).values()))

    def crash(self, receipt, boundary, *, body="Converted content", target=""):
        script = """
import os
from pathlib import Path
import sys
from unittest.mock import patch
import kbforge.importing as imports
from kbforge.repository import Repository
root, raw_path, marker, boundary, target = sys.argv[1:]
repo, receipt = Repository(root), Path(marker)
source, = imports.load_sources(Path(raw_path)).values()
options = {"mode": "update", "target": target} if target else {"mode": "new"}
original_rename, original_write = Path.rename, imports.write_json
def renamed(path, destination):
    if boundary == "before-install" and path.name == "article":
        os._exit(37)
    return original_rename(path, destination)
def write(path, value):
    if ((boundary == "after-article" and path == repo.path("registry", "ids.yaml"))
            or (boundary == "after-receipt" and path == receipt and value.get("status") == "committed")):
        os._exit(37)
    return original_write(path, value)
with patch.object(Path, "rename", renamed), patch.object(imports, "write_json", write):
    imports.install_import(repo, source, confirmation=receipt, **options)
"""
        raw = self.root / "en-US.md"
        raw.write_bytes(self.proposal(body.encode()).editions["en-US.md"])
        result = run([sys.executable, "-B", "-c", script, str(self.collection), str(raw), str(receipt), boundary, target],
                     capture_output=True, timeout=25, cwd=FIXTURE.parents[3])
        self.assertEqual(result.returncode, 37, result.stderr.decode())
        self.assertTrue(self.repo.path("registry", "allocate.lock").is_file())

    @unittest.skipUnless(PANDOC, "Import validation uses local Pandoc.")
    def test_draft_confirmation_crash_reconciles_same_reserved_id(self):
        receipt = self.root / "confirmation.json"
        self.crash(receipt, "after-article")
        before = self.repo.path("articles", "DOC-0001", "en-US.md").read_bytes()
        self.assertEqual(confirmation_record(receipt)["status"], "applying")
        result = recover_import_confirmation(self.repo, receipt)
        self.assertEqual(result["article_id"], "DOC-0001")
        self.assertEqual(recover_import_confirmation(self.repo, receipt), result)
        self.assertIn("DOC-0001", self.repo.reservations())
        self.assertEqual(self.repo.path("articles", "DOC-0001", "en-US.md").read_bytes(), before)
        self.assertEqual(set(self.repo.path("articles").iterdir()), {self.repo.path("articles", "DOC-0001")})
        self.assertFalse(self.repo.path("registry", "allocate.lock").exists())
        self.assertIn(["DOC-0001"], import_receipts(self.repo).values())
        with self.assertRaisesRegex(ValueError, "previous confirmation"):
            install_import(self.repo, self.proposal(b"Converted content"), separate=True, confirmation=receipt)

    @unittest.skipUnless(PANDOC, "Import validation uses local Pandoc.")
    def test_update_preserves_snapshot_and_never_replays_a_revision(self):
        original = install_import(self.repo, self.proposal(b"Original content"))
        target = original.article_id
        path = self.repo.article_path(target, "en-US")
        before = path.read_bytes()
        receipt = self.root / "confirmation.json"
        self.crash(receipt, "before-install", target=target)
        self.assertFalse(path.exists())
        self.assertEqual(recover_import_confirmation(self.repo, receipt), {})
        self.assertEqual(path.read_bytes(), before)
        self.assertFalse(receipt.exists())
        self.crash(receipt, "after-receipt", target=target)
        result = recover_import_confirmation(self.repo, receipt)
        self.assertEqual(recover_import_confirmation(self.repo, receipt), result)
        metadata, body = load_article(path)
        self.assertEqual((metadata["id"], metadata["revision"]), (target, 2))
        self.assertIn("Converted content", body)
        snapshots = list(self.repo.path("history", "imports", target).glob("*/en-US.md"))
        self.assertEqual([snapshot.read_bytes() for snapshot in snapshots], [before])

    @unittest.skipUnless(PANDOC, "Import validation uses local Pandoc.")
    def test_stale_confirmation_creates_neither_record_nor_snapshot(self):
        source = self.proposal(b"Original content")
        target = install_import(self.repo, source).article_id
        path = self.repo.article_path(target, "en-US")
        incoming = self.proposal(b"Converted content")
        intent = self.root / "confirmation.json"
        with TemporaryDirectory() as stage:
            plan = inspect_import(self.repo, incoming, Path(stage), mode="update", target=target)
        intervening = path.read_bytes() + b"\nAnother author."
        path.write_bytes(intervening)
        with self.assertRaisesRegex(ValueError, "changed after this preview"):
            install_import(self.repo, incoming, mode="update", target=target, expected=plan.signature,
                           expected_destination=plan.destination_fingerprint, confirmation=intent)
        self.assertEqual(path.read_bytes(), intervening)
        self.assertFalse(intent.exists())
        self.assertFalse(self.repo.path("history", "imports", target).exists())

    @unittest.skipUnless(PANDOC, "Import validation uses local Pandoc.")
    def test_duplicate_detection_matches_original_docx_across_conversion_changes(self):
        key = "docx:" + sha256(b"fictional Word original").hexdigest()
        first = self.proposal(b"Original conversion")
        installed = install_import(self.repo, Source(first.editions, first.assets, key))
        again = self.proposal(b"Changed conversion output")
        incoming = Source(again.editions, again.assets, key)
        with TemporaryDirectory() as stage:
            plan = inspect_import(self.repo, incoming, Path(stage))
        self.assertEqual(plan.duplicates[0][0], installed.article_id)
        self.assertIn("Previously imported from this source", plan.duplicates[0][1])
        self.assertFalse(plan.permitted())
