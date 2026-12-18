"""Exercise local PDF extraction and the saved document review workflow."""

from hashlib import sha256
from io import BytesIO
from pathlib import Path
import shutil
from subprocess import run
import sys
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic, sleep
import unittest
from unittest.mock import Mock, patch

from kbforge._pdf_worker import MEMORY_EXCEEDED, MEMORY_LIMIT, darwin_process, darwin_resident_memory
from kbforge.document_batches import DocumentBatch
from kbforge.document_ui import confirm_review
from kbforge.importing import confirmation_record, inspect_import, portable_markdown
from kbforge.pdf import pdf_available
from kbforge.pdf_import import TSV_HEADER, convert_pdf, ocr_lines, ocr_tools, text_tools
from kbforge.pdf_process import MAX_DIAGNOSTICS, pdf_tool
from kbforge.repository import Repository, initialize_collection, load_article

PDF_TOOLS = all(text_tools().values())
OCR_TOOLS = all(ocr_tools().values())
ROOT = Path(__file__).resolve().parents[1]


def fictional_pdf(*, text_pages=(("Fictional relay check",),), scanned=False, scan_folio="",
                  scan_text=("FICTIONAL SCANNED RELAY LABEL", "The blue indicator is ready."), encrypt=False):
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.pdfgen.canvas import Canvas
    from PIL import Image, ImageDraw, ImageFont

    output = BytesIO()
    pdf = Canvas(output, pagesize=(612, 432), encrypt="fictional secret" if encrypt else None)
    pdf.setTitle("Fictional document test")
    for lines in text_pages:
        y = 395
        for line in lines:
            if line.isascii():
                pdf.setFont("Helvetica", 18)
            else:
                if "Fictional Chinese" not in pdfmetrics.getRegisteredFontNames():
                    pdfmetrics.registerFont(TTFont("Fictional Chinese", str(ROOT / "example" / "branding" / "NotoSansSC-VF.ttf")))
                pdf.setFont("Fictional Chinese", 18)
            pdf.drawString(35, y, line)
            y -= 35
        pdf.showPage()
    if scanned:
        image = Image.new("RGB", (1000, 650), "white")
        draw = ImageDraw.Draw(image)
        for index, line in enumerate(scan_text):
            name = "InterVariable.ttf" if line.isascii() else "NotoSansSC-VF.ttf"
            font = ImageFont.truetype(str(ROOT / "example" / "branding" / name), 45)
            draw.text((55, 100 + index * 95), line, font=font, fill="black")
        pdf.drawImage(ImageReader(image), 35, 46, width=520, height=338)
        if scan_folio:
            pdf.drawString(38, 14, scan_folio)
        pdf.showPage()
    pdf.save()
    return output.getvalue()


class ToolTest(unittest.TestCase):
    def test_pdf_tool_cancels_a_running_subprocess(self):
        stop = monotonic() + 0.5

        def check():
            if monotonic() >= stop:
                raise ValueError("Stopped by the test deadline.")

        with self.assertRaisesRegex(ValueError, "Stopped by the test deadline"):
            pdf_tool(sys.executable, ["-c", "import time; time.sleep(15)"],
                     label="Test", check=check, limit=64)

    def test_pdf_tool_preserves_binary_stdin_stdout_and_diagnostics_at_limit(self):
        data = bytes(range(64))
        with TemporaryDirectory() as folder:
            source = Path(folder) / "fictional scan.bin"
            source.write_bytes(data)
            code = "import sys; sys.stdout.buffer.write(sys.stdin.buffer.read()); sys.stderr.buffer.write(b'fixture')"
            with source.open("rb") as file:
                output, warnings = pdf_tool(sys.executable, ["-c", code], label="Test",
                                            check=lambda: None, limit=len(data), source=file)
        self.assertEqual(output, data)
        self.assertTrue(warnings)

    def test_pdf_tool_rejects_output_one_byte_above_either_limit(self):
        for stream, size in (("stdout", 65), ("stderr", MAX_DIAGNOSTICS + 1)):
            with self.subTest(stream=stream):
                code = f"import sys; sys.{stream}.buffer.write(b'x' * {size})"
                with self.assertRaisesRegex(ValueError, "output limit"):
                    pdf_tool(sys.executable, ["-c", code], label="Test", check=lambda: None, limit=64)

    def test_darwin_worker_checks_peak_after_a_short_lived_process(self):
        native_command = [sys.executable, "-c", "pass"]
        self.assertEqual(darwin_process(native_command, lambda _: 0, lambda: MEMORY_LIMIT + 1), MEMORY_EXCEEDED)

    @unittest.skipUnless(sys.platform == "darwin", "Requires the macOS process memory API.")
    def test_darwin_worker_rejects_a_live_process_above_the_memory_limit(self):
        native_command = [sys.executable, "-c", "import time; data = b'x' * (96 * 1024 * 1024); time.sleep(3)"]
        with patch("kbforge._pdf_worker.MEMORY_LIMIT", 64 * 1024 * 1024):
            # Use only live samples so the test cannot pass from the post-exit peak check.
            self.assertEqual(darwin_process(native_command, darwin_resident_memory(), lambda: 0), MEMORY_EXCEEDED)

    def test_pdf_extraction_reports_missing_local_tools(self):
        with patch("kbforge.pdf_import.text_tools", return_value={"pdfinfo": None}):
            with self.assertRaisesRegex(ValueError, "Install local Poppler tools"):
                convert_pdf(Path("fictional.pdf"), "fictional.pdf", cancelled=lambda: False)

    def test_tesseract_layout_preserves_and_counts_weak_words(self):
        data = (TSV_HEADER + b"\n5\t1\t1\t1\t1\t1\t10\t20\t30\t40\t44.2\tRelay"
                b"\n5\t1\t1\t1\t1\t2\t10\t20\t30\t40\t98.1\tcheck"
                b"\n5\t1\t1\t2\t1\t1\t10\t20\t30\t40\t80\tNext\n")
        body, weak, damaged = ocr_lines(data)
        self.assertEqual((body, weak, damaged), ("Relay check\n\nNext", 1, False))
        with self.assertRaisesRegex(ValueError, "unreadable page report"):
            ocr_lines(b"not Tesseract TSV")


@unittest.skipUnless(PDF_TOOLS and pdf_available(), "Local PDF tests require Poppler and the PDF fixture dependencies.")
class PDFImportTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.collection = self.root / "collection"
        initialize_collection(self.collection, "Fictional PDF migration", "DOC", 4, "en-US")
        self.repo = Repository(self.collection)

    def convert(self, data, *, ocr_language=""):
        path = self.root / "example.pdf"
        path.write_bytes(data)
        return convert_pdf(path, "Fictional guide.pdf", cancelled=lambda: False, ocr_language=ocr_language)

    def test_bilingual_text_preserves_page_references_and_literal_markdown(self):
        source, warnings, loss = self.convert(fictional_pdf(text_pages=(
            ("Fictional relay check", "检查测试面板。", "# No imported heading", "<script>panel check</script>", "---"),
            ("Confirm the amber light.", "Stage 2"),
        )))
        metadata, body = portable_markdown(source.editions["source.md"])
        self.assertEqual(metadata["title"], "Fictional guide")
        self.assertFalse(source.assets)
        self.assertFalse(loss)
        self.assertTrue(any("reading order" in warning for warning in warnings))
        first, second = body.index("## PDF page 1"), body.index("## PDF page 2")
        self.assertEqual([line for line in body[first:second].splitlines() if line], [
            "## PDF page 1", "Fictional relay check", "检查测试面板。", r"\# No imported heading",
            r"\<script\>panel check\</script\>", r"--\-",
        ])
        self.assertEqual([line for line in body[second:].splitlines() if line], [
            "## PDF page 2", "Confirm the amber light.", "Stage 2",
        ])

    def test_text_keeps_visible_line_breaks_around_a_literal_separator(self):
        # Default extraction can consume a dash and join the separator to the next line.
        source, _, loss = self.convert(fictional_pdf(text_pages=((
            "One fictional relay", "Two fictional draw", "---", "Three fictional relay", "Four fictional relay",
        ),)))
        _, body = portable_markdown(source.editions["source.md"])
        self.assertFalse(loss)
        self.assertEqual([line for line in body.splitlines() if line], [
            "## PDF page 1", "One fictional relay", "Two fictional draw", r"--\-",
            "Three fictional relay", "Four fictional relay",
        ])

    def test_scanned_page_and_image_loss_are_reported_by_page(self):
        source, warnings, loss = self.convert(fictional_pdf(scanned=True))
        _, body = portable_markdown(source.editions["source.md"])
        self.assertTrue(loss)
        self.assertIn("## PDF page 2\n\nNo text was recovered", body)
        self.assertTrue(any("Raster images on PDF pages 2" in warning for warning in warnings))
        self.assertTrue(any("No usable text was recovered from PDF pages 2" in warning for warning in warnings))
        self.assertFalse(source.assets)
        with self.assertRaisesRegex(ValueError, "No usable text"):
            self.convert(fictional_pdf(text_pages=(), scanned=True))

    def test_invalid_encrypted_and_over_limit_pdfs_cannot_produce_proposals(self):
        with self.assertRaisesRegex(ValueError, "PDF header"):
            self.convert(b"no PDF header")
        with self.assertRaisesRegex(ValueError, "readable"):
            self.convert(b"%PDF-1.7\ntruncated")
        with self.assertRaisesRegex(ValueError, "unencrypted"):
            self.convert(fictional_pdf(encrypt=True))
        with patch("kbforge.pdf_import.MAX_PAGES", 1):
            with self.assertRaisesRegex(ValueError, "1 to 1 pages"):
                self.convert(fictional_pdf(text_pages=(("Page one",), ("Page two",))))
        with patch("kbforge.pdf_import.MAX_MARKDOWN", 32):
            with self.assertRaisesRegex(ValueError, "output limit"):
                self.convert(fictional_pdf(text_pages=(("Long fictional label for checking the bounded text pipe",),)))

    def test_requested_ocr_reports_missing_tools_languages_and_page_limit(self):
        scanned = fictional_pdf(text_pages=(), scanned=True)
        with patch("kbforge.pdf_import.ocr_tools", return_value={"tesseract": None}):
            with self.assertRaisesRegex(ValueError, "Install local Tesseract"):
                self.convert(scanned, ocr_language="eng")
        with patch("kbforge.pdf_import.ocr_tools", return_value={"tesseract": "local-ocr", "pdftoppm": "local-rasterizer"}):
            with patch("kbforge.pdf_import.pdf_tool", side_effect=self.missing_ocr_language):
                with self.assertRaisesRegex(ValueError, "local Tesseract language pack chi_sim"):
                    self.convert(scanned, ocr_language="chi_sim")
        with patch("kbforge.pdf_import.MAX_OCR_PAGES", 0):
            with self.assertRaisesRegex(ValueError, "up to 0 pages"):
                self.convert(scanned, ocr_language="eng")

    @staticmethod
    def missing_ocr_language(program, arguments, **options):
        from kbforge.pdf_process import pdf_tool as process

        if program == "local-ocr":
            return b"List of available languages\neng\n", False
        return process(program, arguments, **options)

    @unittest.skipUnless(OCR_TOOLS, "Local OCR tests require Poppler's rasterizer and Tesseract.")
    def test_ocr_is_opt_in_and_retains_text_and_provenance_by_page(self):
        fixture = fictional_pdf(scanned=True, scan_folio="Page 2")
        source, warnings, loss = self.convert(fixture, ocr_language="eng")
        _, text = portable_markdown(source.editions["source.md"])
        self.assertTrue(loss)
        self.assertIn("## PDF page 1\n\nFictional relay check", text)
        self.assertIn("## PDF page 2 (OCR)", text)
        self.assertIn("Embedded PDF text\n\nPage 2", text)
        self.assertIn("FICTIONAL SCANNED RELAY LABEL", text)
        self.assertIn("The blue indicator is ready.", text)
        self.assertTrue(any("Local OCR (English)" in warning for warning in warnings))
        self.assertNotIn("No usable text", text)
        self.assertFalse(source.assets)

    @unittest.skipUnless(OCR_TOOLS, "Local OCR tests require Poppler's rasterizer and Tesseract.")
    def test_scanned_bilingual_pdf_with_local_language_packs(self):
        available = run([ocr_tools()["tesseract"], "--list-langs"], capture_output=True, check=True, timeout=10)
        if b"chi_sim" not in available.stdout.splitlines():
            self.skipTest("Install the optional local Simplified Chinese Tesseract pack.")
        fixture = fictional_pdf(text_pages=(), scanned=True, scan_text=(
            "FICTIONAL LAB", "请检查设备的电源和连接。", "确认指示灯亮起。",
        ))
        source, warnings, loss = self.convert(fixture, ocr_language="chi_sim")
        text = "".join(source.editions["source.md"].decode().split())
        self.assertTrue(loss)
        self.assertIn("FICTIONALLAB", text)
        self.assertIn("确认指示灯", text)
        self.assertTrue(any("Local OCR (Simplified Chinese)" in warning for warning in warnings))

    @unittest.skipUnless(OCR_TOOLS, "Local OCR tests require Poppler's rasterizer and Tesseract.")
    def test_retry_scanned_document_with_ocr_reuses_its_staged_source(self):
        profile = self.root / "staging"
        store = DocumentBatch(self.collection, profile)
        data = fictional_pdf(text_pages=(), scanned=True)
        key = sha256(data).hexdigest()
        store.upload("Scanned relay.pdf", data)
        token = store.load()["id"]
        store.start(token)
        self.wait_for_batch(store)
        self.assertEqual(store.load()["items"][key]["state"], "failed")
        self.assertIn("enable local OCR", store.load()["items"][key]["message"])
        resumed = DocumentBatch(self.collection, profile)
        resumed.start(token, key, ocr_language="eng")
        self.wait_for_batch(resumed)
        batch = resumed.collection_batch(token)
        self.assertEqual(batch["ocr_language"], "eng")
        self.assertEqual(batch["items"][key]["state"], "ready", batch["items"][key])
        self.assertTrue(batch["items"][key]["pdf_loss"])
        self.assertIn(b"FICTIONAL SCANNED RELAY LABEL", resumed.source(batch, key).editions["source.md"])
        self.assertFalse(self.repo.reservations())

    def wait_for_batch(self, store):
        deadline = monotonic() + 20
        while store.converting() and monotonic() < deadline:
            sleep(0.02)
        self.assertFalse(store.converting())

    def test_cancelled_pdf_can_resume_without_writing_or_stopping_the_next_file(self):
        profile = self.root / "staging"
        store = DocumentBatch(self.collection, profile)
        first = fictional_pdf()
        second = fictional_pdf(text_pages=(("Another fictional relay check",),))
        first_key, second_key = sha256(first).hexdigest(), sha256(second).hexdigest()
        store.upload("First relay.pdf", first)
        store.upload("Second relay.pdf", second)
        token = store.load()["id"]
        started, resume = Event(), Event()

        def controlled_conversion(path, name, **options):
            if name == "First relay.pdf":
                started.set()
                if not resume.wait(10):
                    raise ValueError("The test did not release the conversion worker.")
            return convert_pdf(path, name, **options)

        with patch("kbforge.pdf_import.convert_pdf", side_effect=controlled_conversion):
            store.start(token)
            try:
                self.assertTrue(started.wait(10))
                store.cancel(token, first_key)
            finally:
                resume.set()
                self.wait_for_batch(store)
        batch = store.collection_batch(token)
        self.assertEqual(batch["items"][first_key]["state"], "cancelled")
        self.assertFalse((store.item_path(batch, first_key) / "proposal").exists())
        self.assertEqual(batch["items"][second_key]["state"], "ready")
        reopened = DocumentBatch(self.collection, profile)
        reopened.start(token, first_key)
        self.wait_for_batch(reopened)
        self.assertEqual(reopened.collection_batch(token)["items"][first_key]["state"], "ready")
        self.assertFalse(self.repo.reservations())

    def test_pdf_batch_keeps_review_and_requires_acknowledgment_before_writing(self):
        profile = self.root / "staging"
        store = DocumentBatch(self.collection, profile)
        rejected = b"%PDF-1.7\ntruncated fictional input"
        source_data = fictional_pdf(scanned=True)
        store.upload("Invalid source.pdf", rejected)
        store.upload("Fictional source.PDF", source_data)
        key = sha256(source_data).hexdigest()
        token = store.load()["id"]
        with patch("kbforge.document_batches.converter_path", return_value=None):
            store.start(token)
            self.wait_for_batch(store)
        batch = store.select(token, key)
        self.assertEqual(batch["items"][sha256(rejected).hexdigest()]["state"], "failed")
        self.assertEqual(batch["items"][key]["state"], "ready")
        self.assertTrue(batch["items"][key]["pdf_loss"])
        source = store.source(batch, key)
        self.assertEqual(source.origin, "pdf:" + key)
        metadata, body = portable_markdown(source.editions["source.md"])
        metadata.update(owner="Fictional Lab", language="en-US", type="article")
        options = {"mode": "new", "corrections": {"source.md": (metadata, body)}}
        with TemporaryDirectory() as staged:
            plan = inspect_import(self.repo, source, Path(staged), **options)
        self.assertTrue(plan.permitted(), plan.findings)
        store.save_review(token, key, "", {"generation": "review", "options": options, "signature": plan.signature,
                                          "destination": plan.destination_fingerprint})
        reopened = DocumentBatch(self.collection, profile)
        batch = reopened.collection_batch(token)
        self.assertEqual(batch["selected"], key)
        handler = Mock(repo=self.repo)
        values = {"confirm": "yes", "review_generation": "review", "plan_signature": plan.signature}
        with patch("kbforge.document_ui.render_review") as blocked:
            confirm_review(handler, reopened, batch, key, values)
        self.assertIn("Acknowledge the missing or uncertain", blocked.call_args.kwargs["notice"])
        self.assertFalse(self.repo.reservations())
        self.assertFalse(reopened.receipt(batch, key).exists())
        confirm_review(handler, reopened, batch, key, {**values, "ack_pdf_loss": "yes"})
        record = confirmation_record(reopened.receipt(batch, key))
        self.assertEqual(record["status"], "committed")
        confirm_review(handler, reopened, batch, key, {**values, "ack_pdf_loss": "yes"})
        self.assertEqual(set(self.repo.reservations()), {record["article_id"]})
        _, saved_body = load_article(self.repo.article_path(record["article_id"], record["language"]))
        self.assertIn("Fictional relay check", saved_body)
        self.assertIn("## PDF page 2", saved_body)
