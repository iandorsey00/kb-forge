"""Exercise conversion limits, saved reviews and crash-safe confirmation."""

from hashlib import sha256
from io import BytesIO
from pathlib import Path
from subprocess import Popen, run
import base64
import os
import sys
from tempfile import TemporaryDirectory, gettempdir
from threading import Event
from time import monotonic, sleep
import unittest
from unittest.mock import Mock, patch
from xml.dom import minidom
from zipfile import ZIP_DEFLATED, ZipFile

from kbforge.docx import ConversionCancelled, convert_docx, converter_path, package_media, pandoc_output
from kbforge.document_batches import DocumentBatch
from kbforge.docx_tables import TABLE_LAYOUT, TABLE_LOSS, WORD
from kbforge.document_ui import confirm_review, table_review_status
from kbforge.importing import (Source, confirmation_record, import_receipts, inspect_import, install_import,
                               load_sources, portable_markdown, recover_import_confirmation)
from kbforge.local_settings import native_io_path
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


def fictional_complex_docx(path, *, merged=False, nested=False, opaque=False):
    original = fictional_docx(path.with_stem(path.stem + "-original"))
    with ZipFile(original) as archive:
        doc = minidom.parseString(archive.read("word/document.xml"))

    def append(parent, tag):
        return parent.appendChild(doc.createElementNS(WORD, "w:" + tag))

    try:
        table = doc.getElementsByTagNameNS(WORD, "tbl")[0]
        row = table.getElementsByTagNameNS(WORD, "tr")[1]
        first, second = row.getElementsByTagNameNS(WORD, "tc")
        if merged:
            existing = first.getElementsByTagNameNS(WORD, "tcPr")
            props = existing[0] if existing else first.insertBefore(doc.createElementNS(WORD, "w:tcPr"), first.firstChild)
            append(props, "gridSpan").setAttributeNS(WORD, "w:val", "2")
            for para in list(second.getElementsByTagNameNS(WORD, "p")):
                first.appendChild(para)
            row.removeChild(second)
        if nested:
            inner_row = append(append(first, "tbl"), "tr")
            for value in ("Nested valve reading", "校验 42 V"):
                cell = append(inner_row, "tc")
                text = append(append(append(cell, "p"), "r"), "t")
                text.appendChild(doc.createTextNode(value))
            append(first, "p")
        if opaque:
            append(append(append(first, "p"), "r"), "object")
        changed = doc.toxml(encoding="utf-8")
    finally:
        doc.unlink()
    return inject_entries(original, path, {"word/document.xml": changed})


class BatchTest(unittest.TestCase):
    def setUp(self):
        temp_root = Path(gettempdir())
        temporary = self.enterContext(TemporaryDirectory(dir=native_io_path(temp_root)))
        self.root = temp_root / Path(temporary).name
        self.collection = self.root / "collection"
        self.profile = self.root / "staging"
        initialize_collection(self.collection, "Fictional Migration", "DOC", 4, "en-US")
        self.repo = Repository(self.collection)
        self.batch = DocumentBatch(self.collection, self.profile)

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
            source, warnings, table_review = convert_docx(path, path.name, program=PANDOC, cancelled=lambda: False)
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
        self.assertEqual(table_review, "")

    @unittest.skipUnless(PANDOC, "DOCX conversion uses optional local Pandoc.")
    def test_merged_and_nested_tables_keep_readable_cell_text(self):
        for label, options in (("merged", {"merged": True}), ("nested", {"nested": True})):
            with self.subTest(label=label):
                path = fictional_complex_docx(self.root / f"{label}.docx", **options)
                source, _, review = convert_docx(path, path.name, program=PANDOC, cancelled=lambda: False)
                body = source.editions["source.md"].decode("utf-8")
                self.assertEqual(review, TABLE_LAYOUT)
                self.assertIn("Table layout simplified", body)
                self.assertIn("Row 1, cell 1: Indicator", body)
                self.assertIn("Row 3, cell 1: 黄色", body)
                self.assertIn("等待", body)
                self.assertNotIn("[TABLE]", body)
                if label == "nested":
                    self.assertIn("Nested table in row 2, cell 1", body)
                    self.assertIn("Nested valve reading", body)
                    self.assertIn("校验 42 V", body)
                else:
                    self.assertIn("Row 2, cell 1: Blue / Ready", body)

    def test_prior_proposal_with_dropped_table_requires_acknowledgment(self):
        source = Source({"source.md": b"# Fictional log\n\n[TABLE]\n"}, {})
        self.assertEqual(table_review_status({}, source), TABLE_LOSS)

    @unittest.skipUnless(PANDOC, "DOCX conversion uses optional local Pandoc.")
    def test_table_loss_acknowledgment_precedes_new_and_update_writes(self):
        target = install_import(self.repo, self.proposal(b"Original station instructions")).article_id
        article = self.repo.article_path(target, "en-US")
        for mode in ("new", "update"):
            with self.subTest(mode=mode):
                path = fictional_complex_docx(self.root / f"{mode}.docx", nested=mode == "update",
                                              merged=mode == "new", opaque=True)
                # Give each mode its own staging area.
                store = DocumentBatch(self.collection, self.root / f"{mode}-staging")
                data = path.read_bytes()
                store.upload(path.name, data)
                batch_id = store.load()["id"]
                key = sha256(data).hexdigest()
                store.start(batch_id)
                self.wait("DOCX conversion did not finish", lambda: not store.converting())
                batch = store.load()
                source = store.source(batch, key)
                self.assertEqual(batch["items"][key]["table_review"], TABLE_LOSS)
                metadata, body = portable_markdown(source.editions["source.md"])
                self.assertIn("Some table cell content could not be recovered", body)
                self.assertIn("Row 1, cell 1: Indicator", body)
                metadata.update(owner="Fictional Lab", language="en-US", type="article")
                options = {"mode": mode, "target": target if mode == "update" else "",
                           "corrections": {"source.md": (metadata, body)}}
                with TemporaryDirectory() as stage:
                    plan = inspect_import(self.repo, source, Path(stage), **options)
                self.assertTrue(plan.permitted(), plan.findings)
                store.save_review(batch_id, key, "", {"generation": "review", "options": options,
                                  "signature": plan.signature, "destination": plan.destination_fingerprint})
                values = {"confirm": "yes", "review_generation": "review", "plan_signature": plan.signature}
                handler = Mock(repo=self.repo)
                before = article.read_bytes()
                reservations = self.repo.reservations()
                with patch("kbforge.document_ui.render_review") as rejected:
                    confirm_review(handler, store, batch, key, values)
                self.assertIn("Acknowledge the missing", rejected.call_args.kwargs["notice"])
                self.assertFalse(store.receipt(batch, key).exists())
                self.assertEqual(self.repo.reservations(), reservations)
                self.assertEqual(article.read_bytes(), before)
                confirm_review(handler, store, batch, key, {**values, "ack_table_loss": "yes"})
                self.assertEqual(confirmation_record(store.receipt(batch, key))["status"], "committed")
                if mode == "new":
                    self.assertEqual(len(self.repo.reservations()), len(reservations) + 1)
                else:
                    self.assertEqual(load_article(article)[0]["revision"], 2)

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
        with patch("kbforge.document_batches.converter_path", return_value=None):
            with self.assertRaisesRegex(ValueError, "Pandoc is unavailable"):
                self.batch.start(batch_id)
        for filename in ("../escape.docx", "example.pdf", "path\\escape.docx"):
            with self.assertRaises(ValueError):
                self.batch.upload(filename, b"synthetic")
        with patch("kbforge.document_batches.MAX_SOURCE", 8):
            with self.assertRaisesRegex(ValueError, "16 MiB"):
                self.batch.upload("other.docx", b"123456789")
        with patch("kbforge.document_batches.MAX_FILES", 1):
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
            return draft, [], ""

        for filename, data in zip(("first.docx", "second.docx", "third.docx"), (original, second, third)):
            self.batch.upload(filename, data)
        batch_id = self.batch.load()["id"]
        distinct = DocumentBatch(self.root / "different-collection", self.profile)
        distinct.upload("distinct.docx", original)
        with patch("kbforge.document_batches.converter_path", return_value="test-converter"), patch(
                "kbforge.document_batches.convert_docx", side_effect=convert):
            self.batch.start(batch_id)
            self.assertTrue(arrives.wait(10))
            with self.assertRaisesRegex(ValueError, "already running"):
                distinct.start(distinct.load()["id"])
            self.batch.cancel(batch_id)
            self.wait("cancelled batch never stopped", lambda: not self.batch.converting())
            reopened = DocumentBatch(self.collection, self.profile)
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
        self.profile = self.profile / "Fictional workspace with spaces" / "Deep document review"
        self.batch = DocumentBatch(self.collection, self.profile)
        path = fictional_docx(self.root / "fictional.docx")
        self.batch.upload("invalid.docx", b"Not a DOCX")
        self.batch.upload(path.name, path.read_bytes())
        key = sha256(path.read_bytes()).hexdigest()
        batch_id = self.batch.load()["id"]
        self.batch.start(batch_id)
        self.wait("batch did not finish", lambda: not self.batch.converting())
        batch = self.batch.select(batch_id, key)
        self.assertEqual(batch["items"][key]["state"], "ready", batch["items"][key].get("message"))
        self.assertIn("failed", [item["state"] for item in batch["items"].values()])
        proposal = self.batch.source(batch, key)
        self.assertIn("source.md", proposal.editions)
        asset, = proposal.assets
        self.assertEqual(proposal.assets[asset], PNG)
        staged_asset = self.batch.item_path(batch, key) / "proposal" / "assets" / asset
        self.assertGreater(len(str(staged_asset).removeprefix("\\\\?\\")), 260)
        if os.name == "nt":
            self.assertTrue(str(staged_asset).startswith("\\\\?\\"))
        review = {"generation": "test", "options": {"corrections": {"source.md": [{"title": "Review title"}, "Saved Markdown"]}}}
        self.batch.save_review(batch_id, key, "", review)
        reopened = DocumentBatch(self.collection, self.profile)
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
        reopened = DocumentBatch(self.collection, self.profile)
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
