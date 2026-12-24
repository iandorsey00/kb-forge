"""Fictional XLSX sources, bounded PDF conversions and durable review."""

from io import BytesIO
from os import utime
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from time import monotonic, sleep
import unittest
from unittest.mock import patch
from xml.sax.saxutils import quoteattr
from zipfile import ZipFile

from kbforge.backup import backup_collections
from kbforge.collection_restore import preview_restore, restore_collection
from kbforge.importing import confirmation_record, digest, inspect_import
from kbforge.pdf import export_pdf, pdf_available
from kbforge.pdf_import import probe_pdf_tools
from kbforge.publishing import branded_article
from kbforge.repository import Repository, initialize_collection, load_article, write_json
from kbforge.spreadsheet import read_workbook
from kbforge.spreadsheet_batch import SpreadsheetBatch, preview_matches
from test_source_catalog import SourceCatalogFixture


def workbook(path, targets):
    rows = []
    links = []
    rels = []
    for index, target in enumerate(targets, 2):
        rows.append(f'<row r="{index}"><c r="A{index}" t="inlineStr"><is><t>Open</t></is></c>'
                    f'<c r="B{index}" t="inlineStr"><is><t>Fictional assembly procedure</t></is></c></row>')
        links.append(f'<hyperlink ref="A{index}" r:id="rId{index}"/>')
        rels.append(f'<Relationship Id="rId{index}" Type="urn:fixture/hyperlink" '
                    f'TargetMode="External" Target={quoteattr(target)}/>')
    with ZipFile(path, "w") as archive:
        archive.writestr("xl/workbook.xml",
                         '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
                         'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
                         '<sheets><sheet name="Fictional Parts" r:id="rId1"/></sheets></workbook>')
        relation = 'xmlns="http://schemas.openxmlformats.org/package/2006/relationships"'
        archive.writestr("xl/_rels/workbook.xml.rels", f'<Relationships {relation}>'
                         '<Relationship Id="rId1" Type="urn:fixture/worksheet" Target="worksheets/sheet1.xml"/>'
                         '</Relationships>')
        archive.writestr("xl/worksheets/sheet1.xml",
                         '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
                         'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
                         f'<sheetData>{"".join(rows)}</sheetData><hyperlinks>{"".join(links)}</hyperlinks></worksheet>')
        archive.writestr("xl/worksheets/_rels/sheet1.xml.rels", f'<Relationships {relation}>{"".join(rels)}</Relationships>')


def sample_pdf(message, *, scan=False):
    from PIL import Image, ImageDraw, ImageFont
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen.canvas import Canvas

    writer = BytesIO()
    pdf = Canvas(writer, pagesize=(595, 842))
    if scan:
        import reportlab

        font = Path(reportlab.__file__).with_name("fonts") / "Vera.ttf"
        face = ImageFont.truetype(str(font), 34)
        picture = Image.new("RGB", (800, 500), "white")
        ImageDraw.Draw(picture).text((48, 90), message, fill="black", font=face)
        pdf.drawImage(ImageReader(picture), 0, 0, 595, 842, preserveAspectRatio=True)
    else:
        pdf.setFont("Helvetica-Bold", 20)
        pdf.drawString(32, 780, "Assembly sequence")
        pdf.setFont("Helvetica", 11)
        pdf.drawString(32, 742, message)
        pdf.drawImage(ImageReader(Image.new("RGB", (150, 80), "blue")), 32, 560, 150, 80)
        pdf.drawString(32, 520, "Check the indicator after assembly.")
    pdf.save()
    return writer.getvalue()


class SpreadsheetImportTest(unittest.TestCase):
    def setUp(self):
        self.temp = Path(self.enterContext(TemporaryDirectory()))
        self.xlsx = self.temp / "fixture.xlsx"
        self.source = self.temp / "Renamed"
        self.source.mkdir()
        self.repo_path = self.temp / "collection"
        initialize_collection(self.repo_path, "Fictional Collection", "TEST", 5, "en-US")
        self.repo = Repository(self.repo_path)
        config = self.repo.config
        config["spreadsheet_import"] = {"owner": "Fictional Operations", "author": "Fictional Editor",
                                        "categories": ["Fictional Products"]}
        config["templates"]["drawing"] = {"label": "Fictional Drawing", "sections": [], "presentation": "original-pdf"}
        write_json(self.repo.path("kbforge.yaml"), config)
        self.repo = Repository(self.repo_path)
        self.profile = self.temp / "private"
        self.store = SpreadsheetBatch(self.repo, self.profile)

    def matches(self, *roots):
        return preview_matches(str(self.xlsx), [str(root) for root in roots], "Fictional Parts", "A", "B", 2)

    def test_xlsx_link_coordinates_relative_paths_and_ambiguous_fallback(self):
        for folder in ("controls", "auxiliary"):
            (self.source / folder).mkdir()
            (self.source / folder / "Guide.pdf").write_bytes(b"%PDF-Fictional")
        downloaded = self.temp / "download.zip"
        with ZipFile(downloaded, "w") as archive:
            archive.writestr("Renamed Export/other/unique-guide.pdf", b"%PDF-Fictional")
        targets = ("https://example.invalid/files/Old/controls/Guide.pdf?view=1&region=2",
                   "https://example.invalid/files/GUIDE.pdf",
                   "https://example.invalid/Old/UNIQUE-GUIDE.pdf",
                   "https://example.invalid/Missing.pdf")
        workbook(self.xlsx, targets)
        preview = self.matches(self.source, downloaded)
        items = list(preview["items"].values())
        self.assertEqual([(item["cell"], item["target"], item["state"]) for item in items],
                         [(f"A{number}", target, state) for number, (target, state) in
                          enumerate(zip(targets, ("matched", "ambiguous", "matched", "missing")), 2)])
        self.assertEqual(preview["candidates"][items[0]["selected"]]["name"], "controls/Guide.pdf")
        self.assertEqual(len(items[1]["matches"]), 2)
        self.assertFalse(self.store.manifest.exists())
        self.assertFalse(self.repo.reservations())

    def test_rejects_damaged_workbook_and_unsafe_download(self):
        self.xlsx.write_bytes(b"invalid")
        with self.assertRaisesRegex(ValueError, "could not be read"):
            read_workbook(self.xlsx, "", "A", "", 2)
        workbook(self.xlsx, ["fixture.pdf"])
        archive = self.temp / "escaped.zip"
        with ZipFile(archive, "w") as package:
            package.writestr("../escaped.pdf", b"%PDF-Fictional")
        with self.assertRaises(ValueError):
            self.matches(archive)
        self.assertFalse((self.temp / "escaped.pdf").exists())

    @unittest.skipUnless(shutil.which("pandoc"), "Pandoc is required")
    def test_contents_cleanup_keeps_the_saved_markdown(self):
        path = self.repo.article_path("TEST-00001", "en-US")
        path.parent.mkdir()
        draft = {"title": "Fictional reference", "id": "TEST-00001", "type": "article", "language": "en-US"}
        sections = "## Setup\n\nPreparation.\n\n## Procedure\n\nSteps.\n\n## Verification\n\nChecks."
        old_contents = "## Contents\n\n- [Setup](#setup)\n\n"
        markup = branded_article(self.repo, path, article=(draft, sections))
        self.assertIn('class="publication-contents"', markup)
        body = old_contents + sections
        from kbforge.repository import save_article

        save_article(path, draft, body)
        original = path.read_bytes()
        self.repo.templates["article"]["replace_static_contents"] = False
        saved = branded_article(self.repo, path)
        self.assertIn('id="contents"', saved)
        self.assertNotIn('class="publication-contents"', saved)
        self.repo.templates["article"]["replace_static_contents"] = True
        cleaned = branded_article(self.repo, path)
        self.assertIn('class="publication-contents"', cleaned)
        self.assertNotIn('id="contents"', cleaned)
        self.assertEqual(path.read_bytes(), original)

    def convert(self, key, *, retry="", ocr_language=""):
        batch = self.store.load()
        self.store.start(batch["id"], retry=retry, ocr_language=ocr_language)
        deadline = monotonic() + 35
        while self.store.converting() and monotonic() < deadline:
            sleep(.05)
        result = self.store.load()
        self.assertEqual(result["items"][key]["state"], "ready", result["items"][key].get("message"))
        return result

    def review(self, batch, key, *, reason=""):
        with TemporaryDirectory() as directory:
            source = self.store.source(batch, key)
            plan = inspect_import(self.repo, source, Path(directory))
        prior = self.store.review(batch, key).get("generation", "")
        self.store.save_review(batch["id"], key, prior, {"generation": "current", "signature": plan.signature,
                                                        "options": {"mode": "new"}})
        values = {"confirm": "yes", "plan_signature": plan.signature, "review_generation": "current",
                  "ack_pdf_loss": "yes", "separate": "yes" if reason else "", "separate_reason": reason}
        return plan, values

    @unittest.skipUnless(pdf_available() and all(shutil.which(tool) for tool in
                         ("pandoc", "pdfinfo", "pdftoppm", "pdftotext", "pdfimages")), "Local PDF tools required")
    def test_review_layout_deduplicate_resume_and_backup_restore(self):
        probe_pdf_tools()
        first = sample_pdf("Start with the blue fixture.")
        second = sample_pdf("Attach the sleeve to the fixture.")
        (self.source / "a.pdf").write_bytes(first)
        (self.source / "b.pdf").write_bytes(first)
        (self.source / "c.pdf").write_bytes(second)
        workbook(self.xlsx, ["a.pdf", "b.pdf", "c.pdf"])
        preview = self.matches(self.source)
        one, duplicate, distinct = preview["items"]
        batch = self.store.save_matches(preview, digest(preview))
        self.store.stage_row(batch["id"], one, preview["items"][one]["selected"])
        batch = self.convert(one)
        plan, values = self.review(batch, one)
        self.assertIn("## Assembly sequence", plan.editions["en-US"][1], batch["items"][one]["warnings"])
        body = plan.editions["en-US"][1]
        self.assertLess(body.index("Start with the blue"), body.index("assets/page-1-figure-1.png"))
        self.assertLess(body.index("assets/page-1-figure-1.png"), body.index("Check the indicator"))
        with patch.object(self.store, "complete", side_effect=RuntimeError("Interrupted after receipt")):
            with self.assertRaisesRegex(RuntimeError, "Interrupted"):
                self.store.confirm(batch["id"], one, values)
        self.store = SpreadsheetBatch(self.repo, self.profile)
        self.assertEqual(self.store.recover_row(batch["id"], one)["article_id"], "TEST-00001")
        self.store.stage_row(batch["id"], duplicate, preview["items"][duplicate]["selected"])
        self.assertEqual(self.store.load()["items"][duplicate]["state"], "reused")
        self.assertEqual(len(list(self.repo.scan())), 1)

        self.store.stage_row(batch["id"], distinct, preview["items"][distinct]["selected"], "drawing")
        batch = self.convert(distinct)
        plan, values = self.review(batch, distinct)
        self.assertTrue(plan.duplicates)
        with self.assertRaisesRegex(ValueError, "Possible duplicate"):
            self.store.confirm(batch["id"], distinct, values)
        _, values = self.review(batch, distinct, reason="Fictional product with a different assembly method.")
        self.store.confirm(batch["id"], distinct, values)
        receipt = confirmation_record(self.store.receipt(batch, distinct))
        self.assertEqual(receipt["separate_reason"], values["separate_reason"])
        original = self.repo.article_path("TEST-00002", "en-US")
        self.assertEqual(export_pdf(self.repo, original), second)
        self.assertEqual((self.source / "a.pdf").read_bytes(), first)

        backup = self.temp / "fictional-backup.zip"
        backup_collections(self.repo.root, backup, record=False)
        destination = self.temp / "restored"
        restore_collection(backup, destination, preview_restore(backup, destination).fingerprint)
        restored = Repository(destination)
        self.assertEqual({path.relative_to(self.repo.root): path.read_bytes() for path in self.repo.root.rglob("*")
                          if path.is_file() and not path.name.endswith(".lock")},
                         {path.relative_to(destination): path.read_bytes() for path in destination.rglob("*")
                          if path.is_file() and not path.name.endswith(".lock")})
        self.assertFalse([finding for finding in restored.validate() if finding[0] == "Error"])
        self.assertEqual(load_article(restored.article_path("TEST-00001", "en-US"))[0]["owner"], "Fictional Operations")

    @unittest.skipUnless(pdf_available() and all(shutil.which(tool) for tool in
                         ("pandoc", "pdfinfo", "pdftotext", "pdfimages", "pdftoppm", "tesseract")), "Local OCR tools required")
    def test_scan_cancellation_and_changed_bytes_block_a_saved_approval(self):
        from kbforge.pdf_import import ocr_programs

        try:
            ocr_programs("eng", lambda: None)
        except ValueError as error:
            self.skipTest(str(error))
        pdf = sample_pdf("CHECK THE FIXTURE", scan=True)
        path = self.source / "scan.pdf"
        path.write_bytes(pdf)
        workbook(self.xlsx, ["scan.pdf"])
        preview = self.matches(self.source)
        key, = preview["items"]
        batch = self.store.save_matches(preview, digest(preview))
        self.store.stage_row(batch["id"], key, preview["items"][key]["selected"])
        self.store.cancel(batch["id"], key)
        self.assertEqual(self.store.load()["items"][key]["state"], "cancelled")
        batch = self.convert(key, retry=key, ocr_language="eng")
        plan, values = self.review(batch, key)
        self.assertIn("CHECK THE", plan.editions["en-US"][1])
        self.assertTrue(batch["items"][key]["pdf_loss"])
        before = path.stat()
        path.write_bytes(pdf[:-1] + b"X")
        utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
        with self.assertRaisesRegex(ValueError, "PDF changed after review"):
            self.store.confirm(batch["id"], key, values)
        self.assertFalse(self.repo.reservations())
        path.write_bytes(pdf)
        utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
        self.store.confirm(batch["id"], key, values)
        self.assertEqual(len(list(self.repo.scan())), 1)



class SpreadsheetPagesTest(SourceCatalogFixture, unittest.TestCase):
    def test_match_preview_is_local_and_saves_only_on_confirmation(self):
        import re

        route = "/import/spreadsheet"
        self.assertNotIn(route.encode(), self.request("/import", remote=True)[1])
        self.request(route, remote=True, status=404)
        self.request(route, cross_site=True, status=404)
        book = self.roots[0] / "fictional.xlsx"
        workbook(book, ["https://example.invalid/Fictional%20Guide.pdf?ref=fixture"])
        self.source("Fictional Guide.pdf", b"%PDF-fictional")
        form = {"action": "preview", "workbook": str(book), "roots": str(self.roots[0]),
                "worksheet": "Fictional Parts", "link_column": "A", "title_column": "B", "first_row": "2"}
        _, html = self.request(route, form)
        self.assertIn(b"Fictional Guide.pdf", html)
        self.assertIn(b"https://example.invalid/Fictional%20Guide.pdf?ref=fixture", html)
        self.assertFalse(SpreadsheetBatch(self.repo).manifest.exists())
        signature = re.search(rb'name="preview" value="([a-f0-9]+)"', html)[1].decode()
        self.request(route, {**form, "action": "save", "preview": signature}, status=303)
        self.assertIn(b"Spreadsheet batch", self.request(route)[1])
        row, = SpreadsheetBatch(self.repo).load()["items"].values()
        self.assertEqual(row["cell"], "A2")
        self.assertIn(b"Local PDF", self.request(route + "?file=" + row["key"])[1])
