"""Exercise local PDF extraction and the saved document review workflow."""

from hashlib import sha256
from io import BytesIO
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory
from time import monotonic, sleep
import unittest
from unittest.mock import Mock, patch

from kbforge.document_batches import DocumentBatch
from kbforge.document_ui import confirm_review
from kbforge.importing import confirmation_record, inspect_import, portable_markdown
from kbforge.pdf import pdf_available
from kbforge.pdf_import import convert_pdf, text_tools
from kbforge.pdf_process import pdf_tool
from kbforge.repository import Repository, initialize_collection, load_article

PDF_TOOLS = all(text_tools().values())
ROOT = Path(__file__).resolve().parents[1]


def fictional_pdf(*, text_pages=(("Fictional relay check",),), scanned=False, encrypt=False):
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.cidfonts import UnicodeCIDFont
    from reportlab.pdfgen.canvas import Canvas
    from PIL import Image, ImageDraw

    output = BytesIO()
    pdf = Canvas(output, pagesize=(612, 432), encrypt="fictional secret" if encrypt else None)
    pdf.setTitle("Fictional document test")
    for lines in text_pages:
        y = 395
        for line in lines:
            if line.isascii():
                pdf.setFont("Helvetica", 18)
            else:
                pdfmetrics.registerFont(UnicodeCIDFont("STSong-Light"))
                pdf.setFont("STSong-Light", 18)
            pdf.drawString(35, y, line)
            y -= 35
        pdf.showPage()
    if scanned:
        image = Image.new("RGB", (1000, 650), "white")
        draw = ImageDraw.Draw(image)
        draw.rectangle((30, 40, 970, 610), outline="black", width=4)
        draw.text((60, 115), "FICTIONAL SCANNED RELAY LABEL", fill="black")
        pdf.drawImage(ImageReader(image), 35, 46, width=520, height=338)
        pdf.showPage()
    pdf.save()
    return output.getvalue()


class ToolTest(unittest.TestCase):
    def test_pdf_tool_cancels_a_running_subprocess_and_bounds_output(self):
        stop = monotonic() + 0.2

        def check():
            if monotonic() >= stop:
                raise ValueError("Stopped by the test deadline.")

        with self.assertRaisesRegex(ValueError, "Stopped by the test deadline"):
            pdf_tool(sys.executable, ["-c", "import time; time.sleep(15)"],
                     label="Test", check=check, limit=64)
        with self.assertRaisesRegex(ValueError, "output limit"):
            pdf_tool(sys.executable, ["-c", "print('x' * 2000)"], label="Test", check=lambda: None, limit=64)

    def test_pdf_extraction_reports_missing_local_tools(self):
        with patch("kbforge.pdf_import.text_tools", return_value={"pdfinfo": None}):
            with self.assertRaisesRegex(ValueError, "Install local Poppler tools"):
                convert_pdf(Path("fictional.pdf"), "fictional.pdf", cancelled=lambda: False)


@unittest.skipUnless(PDF_TOOLS and pdf_available(), "Local PDF tests require Poppler and the PDF fixture dependencies.")
class PDFImportTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.collection = self.root / "collection"
        initialize_collection(self.collection, "Fictional PDF migration", "DOC", 4, "en-US")
        self.repo = Repository(self.collection)

    def convert(self, data):
        path = self.root / "example.pdf"
        path.write_bytes(data)
        return convert_pdf(path, "Fictional guide.pdf", cancelled=lambda: False)

    def test_bilingual_text_preserves_page_references_and_literal_markdown(self):
        source, warnings, loss = self.convert(fictional_pdf(text_pages=(
            ("Fictional relay check", "检查测试面板。", "# No imported heading", "<script>panel check</script>"),
            ("Confirm the amber light.", "Stage 2"),
        )))
        metadata, body = portable_markdown(source.editions["source.md"])
        self.assertEqual(metadata["title"], "Fictional guide")
        self.assertFalse(source.assets)
        self.assertFalse(loss)
        self.assertTrue(any("reading order" in warning for warning in warnings))
        first, second = body.index("## PDF page 1"), body.index("## PDF page 2")
        self.assertIn("检查测试面板", body[first:second])
        self.assertIn(r"\# No imported heading", body[first:second])
        self.assertIn(r"\<script\>", body[first:second])
        self.assertIn("Confirm the amber light.", body[second:])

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
            deadline = monotonic() + 15
            while store.converting() and monotonic() < deadline:
                sleep(0.02)
        self.assertFalse(store.converting())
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
        _, saved_body = load_article(self.repo.article_path(record["article_id"], record["language"]))
        self.assertIn("Fictional relay check", saved_body)
        self.assertIn("## PDF page 2", saved_body)
