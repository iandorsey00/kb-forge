"""Regression checks for the built-in paginated PDF renderer."""

from io import BytesIO
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from kbforge.pdf import export_pdf, pdf_available
from kbforge.publishing import export_html, export_pdfs, render_body
from kbforge.repository import Repository, load_article, save_article


@unittest.skipUnless(pdf_available(), "Optional PDF dependencies are missing")
class PublishingTest(unittest.TestCase):
    @patch("kbforge.pdf_fonts.default_cjk_paths", return_value=())
    def test_export_published_pdfs_to_flat_folder(self, _):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            collection = root / "collection"
            shutil.copytree(Path(__file__).resolve().parents[1] / "example", collection)
            repo = Repository(collection)
            retired = repo.article_path("FIELD-000003", "zh-CN")
            metadata, body = load_article(retired)
            save_article(retired, {**metadata, "status": "retired"}, body)
            output = root / "pdfs"
            self.assertEqual(export_pdfs(repo, output), 3)
            self.assertEqual(
                {file.name for file in output.iterdir()},
                {
                    "FIELD-000001 [en-US] Restore a room display with no signal.pdf",
                    "FIELD-000001 [zh-CN] 处理会议室显示屏无信号的问题.pdf",
                    "FIELD-000002 North America loaner cable addendum.pdf",
                },
            )
            self.assertTrue(all(file.read_bytes().startswith(b"%PDF-") for file in output.iterdir()))
            with self.assertRaises(FileExistsError):
                export_pdfs(repo, output)

            article = repo.article_path("FIELD-000002", "en-US")
            metadata, body = load_article(article)
            save_article(article, {**metadata, "cover_pdf": "missing.pdf"}, body)
            failed = root / "failed"
            with self.assertRaisesRegex(ValueError, r"FIELD-000002 \(en-US\)"):
                export_pdfs(repo, failed)
            self.assertFalse(failed.exists())

    def test_centered_tiles_supports_letter_default_and_a4(self):
        from PIL import Image
        from pypdf import PdfReader
        from reportlab.lib.pagesizes import A4, LETTER

        with TemporaryDirectory() as directory:
            collection = Path(directory) / "collection"
            shutil.copytree(Path(__file__).resolve().parents[1] / "example", collection)
            repo = Repository(collection)
            for name, size in (("cover.png", (60, 40)), ("band.png", (60, 6))):
                Image.new("RGB", size, "lightgray").save(repo.path("branding", name))
            repo.config["publishing"] = {
                "pdf_layout": "centered-tiles", "cover_image": "cover.png",
                "header_image": "band.png", "footer_image": "band.png",
                "toc_depth": 0,
            }
            edition = repo.article_path("FIELD-000001", "en-US")
            metadata, body = load_article(edition)
            metadata.update(status="draft", cover_note="Sample note for the cover.")
            for paper, dimensions in ((None, LETTER), ("A4", A4)):
                with self.subTest(paper=paper or "Letter (default)"):
                    if paper:
                        repo.config["publishing"]["paper"] = paper
                    pdf = PdfReader(BytesIO(export_pdf(repo, edition, article=(metadata, body))))
                    self.assertEqual(len(pdf.pages), 2)
                    for page in pdf.pages:
                        self.assertAlmostEqual(float(page.mediabox.width), dimensions[0], places=2)
                        self.assertAlmostEqual(float(page.mediabox.height), dimensions[1], places=2)
                    cover = pdf.pages[0].extract_text()
                    self.assertIn("Draft", cover)
                    self.assertIn("Sample note for the cover.", cover)
                    self.assertIn("Updated", cover)
                    interior = pdf.pages[1].extract_text()
                    self.assertIn("FIELD-000001", interior)
                    self.assertIn("Page 2", interior)

    def test_task_markers_and_bundled_symbol_fallback(self):
        from pypdf import PdfReader

        with TemporaryDirectory() as directory:
            collection = Path(directory) / "collection"
            shutil.copytree(Path(__file__).resolve().parents[1] / "example", collection)
            repo = Repository(collection)
            repo.config.pop("publishing", None)
            article = repo.article_path("FIELD-000001", "en-US")
            meta, _ = load_article(article)
            save_article(article, meta, "## Checklist\n\n- [ ] To do\n- [x] Done\n\nSymbols: ☐ ☑ ☒ ✓\n")
            pdf = PdfReader(BytesIO(export_pdf(repo, article)))
            text = "".join(page.extract_text() for page in pdf.pages)
            self.assertEqual(text.count("☐"), 2)
            self.assertEqual(text.count("☒"), 2)
            self.assertNotIn("•", text)
            self.assertIn("Symbols: ☐ ☑ ☒ ✓", text)

    def test_missing_glyphs_render_as_hollow_squares(self):
        from pypdf import PdfReader

        with TemporaryDirectory() as directory:
            collection = Path(directory) / "collection"
            shutil.copytree(Path(__file__).resolve().parents[1] / "example", collection)
            repo = Repository(collection)
            repo.config.pop("publishing", None)
            article = repo.article_path("FIELD-000001", "en-US")
            metadata, _ = load_article(article)
            body = (
                "## Step \uf0d8\n\n"
                "Text \uf0d8 and ✓.\n\n"
                "| Status |\n| --- |\n| Ready \uf0d8 |\n\n"
                "```text\n  A\uf0d8B\n```\n"
            )
            save_article(article, {**metadata, "title": "Example \uf0d8"}, body)
            source = article.read_bytes()
            with self.assertLogs("kbforge.pdf_renderer", level="WARNING") as logs:
                pdf = PdfReader(BytesIO(export_pdf(repo, article)))
            self.assertEqual(len(logs.records), 1)
            self.assertEqual(logs.records[0].getMessage().count("U+F0D8"), 1)
            pages = [page.extract_text() for page in pdf.pages]
            self.assertIn("Example □", pages[0])
            self.assertIn("Step □", pages[1])
            for text in ("Step □", "Text □ and ✓.", "Ready □", "  A□B"):
                self.assertIn(text, pages[2])
            self.assertEqual(article.read_bytes(), source)

    def test_sized_list_image_and_distinct_quote_and_code_fills(self):
        from pypdf import PdfReader

        with TemporaryDirectory() as directory:
            collection = Path(directory) / "collection"
            shutil.copytree(Path(__file__).resolve().parents[1] / "example", collection)
            repo = Repository(collection)
            article = repo.article_path("FIELD-000001", "en-US")
            meta, _ = load_article(article)
            body = (
                "## Steps\n\n"
                "1. List text\n\n"
                "   ![Selector](assets/input-selector.png){width=40%}\n\n"
                "> Quoted text\n\n"
                "```text\n  Preformatted text\n```\n"
            )
            save_article(article, meta, body)
            pdf = PdfReader(BytesIO(export_pdf(repo, article)))
            page = pdf.pages[2]
            body_origin = {}

            def visit(text, cm, tm, font, size):
                if "List text" in text:
                    body_origin.update(x=cm[4] + tm[4], size=size)

            page.extract_text(visitor_text=visit)
            self.assertEqual(body_origin["size"], 11)
            operations = page.get_contents().operations
            image_index = max(
                index
                for index, (_, operator) in enumerate(operations)
                if operator == b"Do"
            )
            image_width, _, _, _, _, _ = operations[image_index - 1][0]
            self.assertLess(image_width, float(page.mediabox.width) * 0.4)
            self.assertAlmostEqual(
                operations[image_index - 3][0][4],
                body_origin["x"],
                places=3,
            )
            rgb_fills = {
                tuple(round(float(channel) * 255) for channel in operands)
                for operands, operator in operations
                if operator == b"rg"
            }
            from kbforge.palette import paper_palette, rgb

            palette = paper_palette(repo.config["branding"])
            self.assertNotEqual(palette["quote"], palette["code-fill"])
            self.assertIn(rgb(palette["quote"]), rgb_fills)
            self.assertIn(rgb(palette["code-fill"]), rgb_fills)
            self.assertIn(rgb(palette["brand"]), rgb_fills)

            html = render_body(repo, article, body)
            self.assertIn('style="width:40.0%"', html)
            self.assertIn("<blockquote>", html)

            fixed_width = "## Steps\n\n![Selector](assets/input-selector.png){width=200}\n"
            save_article(article, meta, fixed_width)
            pdf = PdfReader(BytesIO(export_pdf(repo, article)))
            operations = pdf.pages[2].get_contents().operations
            image_index = max(index for index, (_, op) in enumerate(operations) if op == b"Do")
            self.assertAlmostEqual(float(operations[image_index - 1][0][0]), 150, places=3)

            near_boundary = (
                "## Steps\n\n"
                + "Filler paragraph.\n\n" * 24
                + "## Figure heading\n\n"
                + "![Adjacent figure](assets/input-selector.png){width=60%}\n"
            )
            save_article(article, meta, near_boundary)
            pdf = PdfReader(BytesIO(export_pdf(repo, article)))
            for page in pdf.pages[2:]:
                text = page.extract_text()
                if "Figure heading" in text:
                    self.assertIn("Adjacent figure", text)
                    break
            else:
                self.fail("Expected the figure heading in the PDF body")

    def test_contents_links_land_on_their_heading_pages(self):
        from pypdf import PdfReader

        repo = Repository(Path(__file__).resolve().parents[1] / "example")
        article = repo.article_path("FIELD-000002", "en-US")
        pdf = PdfReader(BytesIO(export_pdf(repo, article)))
        self.assertIn("Table of Contents", pdf.pages[1].extract_text())
        self.assertRegex(pdf.pages[1].extract_text(), r"(?:\.\s*){3,}3\b")
        annotations = pdf.pages[1]["/Annots"]
        self.assertTrue(annotations)
        for entry in annotations:
            target = entry.get_object()["/Dest"][0].get_object()
            self.assertEqual(pdf.get_page_number(target), 2)
        self.assertIn("Steps", pdf.pages[2].extract_text())

    def test_custom_cover_reorders_fields_and_keeps_contents(self):
        from pypdf import PdfReader

        repo = Repository(Path(__file__).resolve().parents[1] / "example")
        article = repo.article_path("FIELD-000002", "en-US")
        repo.config.setdefault("publishing", {})["cover_layout"] = [
            {"field": "title", "x": 10, "y": 28, "width": 80, "height": 12},
            {"field": "id", "x": 10, "y": 12, "width": 80, "height": 5},
            {"text": "Internal copy", "x": 10, "y": 80, "width": 80, "height": 5},
        ]
        pdf = PdfReader(BytesIO(export_pdf(repo, article)))
        positions = {}

        def visit(text, cm, tm, font, size):
            for label in ("FIELD-000002", "Internal copy"):
                if label in text:
                    positions[label] = cm[5] + tm[5]

        pdf.pages[0].extract_text(visitor_text=visit)
        self.assertGreater(positions["FIELD-000002"], positions["Internal copy"])
        self.assertIn("Table of Contents", pdf.pages[1].extract_text())

        repo.config["publishing"]["cover_layout"][0]["height"] = 0.1
        with self.assertRaisesRegex(ValueError, "Cover element 1 text does not fit"):
            export_pdf(repo, article)

    def test_cover_note_appears_on_generated_cover(self):
        from pypdf import PdfReader

        repo = Repository(Path(__file__).resolve().parents[1] / "example")
        article = repo.article_path("FIELD-000002", "en-US")
        metadata, body = load_article(article)
        metadata["cover_note"] = "Fictional cover note.\nSecond line."
        publishing = repo.config.setdefault("publishing", {})
        title = {"field": "title", "x": 10, "y": 24, "width": 80, "height": 12}
        note = {"field": "cover_note", "x": 10, "y": 62, "width": 80, "height": 10}
        for layout in (None, [title], [title, note]):
            with self.subTest(layout=layout):
                if layout is None:
                    publishing.pop("cover_layout", None)
                else:
                    publishing["cover_layout"] = layout
                pdf = PdfReader(BytesIO(export_pdf(repo, article, article=(metadata, body))))
                self.assertIn("Fictional cover note.\nSecond line.", pdf.pages[0].extract_text())
                self.assertNotIn("Fictional cover note.", "".join(page.extract_text() for page in pdf.pages[1:]))

    def test_generated_covers_label_the_revision_in_each_language(self):
        from pypdf import PdfReader

        with TemporaryDirectory() as directory:
            collection = Path(directory) / "collection"
            shutil.copytree(Path(__file__).resolve().parents[1] / "example", collection)
            repo = Repository(collection)
            publishing = repo.config.setdefault("publishing", {})
            for language, label in (("en-US", "Revision 7"), ("zh-CN", "修订版 7")):
                article = repo.article_path("FIELD-000001", language)
                metadata, body = load_article(article)
                save_article(article, {**metadata, "revision": 7}, body)
                for custom in (False, True):
                    with self.subTest(language=language, custom=custom):
                        if custom:
                            publishing["cover_layout"] = [
                                {"field": "revision", "x": 10, "y": 15, "width": 70, "height": 10},
                            ]
                        else:
                            publishing.pop("cover_layout", None)
                        pdf = PdfReader(BytesIO(export_pdf(repo, article)))
                        self.assertIn(label, " ".join(pdf.pages[0].extract_text().split()))

    def test_author_is_visible_and_written_to_pdf_properties(self):
        from pypdf import PdfReader

        with TemporaryDirectory() as directory:
            root = Path(directory)
            collection = root / "collection"
            shutil.copytree(Path(__file__).resolve().parents[1] / "example", collection)
            repo = Repository(collection)
            article = repo.article_path("FIELD-000002", "en-US")
            metadata, body = load_article(article)
            self.assertNotIn(
                "Author:",
                PdfReader(BytesIO(export_pdf(repo, article))).pages[2].extract_text(),
            )
            save_article(article, {**metadata, "author": "Alex & Casey"}, body)

            site = root / "site"
            export_html(repo, site, include_pdfs=False)
            html = (site / "articles/FIELD-000002/en-US.html").read_text(
                encoding="utf-8"
            )
            self.assertIn("<dt>Author</dt><dd>Alex &amp; Casey</dd>", html)

            pdf = PdfReader(BytesIO(export_pdf(repo, article)))
            self.assertEqual(pdf.metadata.author, "Alex & Casey")
            self.assertIn("Author: Alex & Casey", pdf.pages[2].extract_text())

            repo.config.setdefault("publishing", {})["cover_layout"] = [
                {"field": "author", "x": 10, "y": 20, "width": 80, "height": 10}
            ]
            pdf = PdfReader(BytesIO(export_pdf(repo, article)))
            self.assertIn("Alex & Casey", pdf.pages[0].extract_text())
            self.assertNotIn("Author:", pdf.pages[2].extract_text())

    def test_site_downloads_only_published_editions_and_keeps_table_text(self):
        from pypdf import PdfReader

        with TemporaryDirectory() as directory:
            root = Path(directory)
            collection = root / "collection"
            shutil.copytree(Path(__file__).resolve().parents[1] / "example", collection)
            repo = Repository(collection)
            # The regression runs on machines without a CJK system font.
            for article in collection.glob("articles/*/zh-CN.md"):
                metadata, body = load_article(article)
                save_article(article, {**metadata, "status": "draft"}, body)
            site = root / "site"
            export_html(repo, site)
            self.assertEqual(
                {path.relative_to(site).as_posix() for path in site.rglob("*.pdf")},
                {"articles/FIELD-000001/en-US.pdf", "articles/FIELD-000002/en-US.pdf"},
            )
            self.assertIn(
                'href="articles/FIELD-000001/en-US.pdf" download="FIELD-000001 Restore a room display with no signal.pdf"',
                (site / "index.html").read_text(encoding="utf-8"),
            )
            self.assertIn(
                'href="en-US.pdf" download="FIELD-000001 Restore a room display with no signal.pdf"',
                (site / "articles/FIELD-000001/en-US.html").read_text(encoding="utf-8"),
            )
            pdf = PdfReader(site / "articles/FIELD-000001/en-US.pdf")
            text = "\n".join(page.extract_text() for page in pdf.pages)
            self.assertIn("Screen message", text)
            self.assertIn("Unsupported format", text)

            article = repo.article_path("FIELD-000002", "en-US")
            metadata, body = load_article(article)
            save_article(article, {**metadata, "cover_pdf": "missing.pdf"}, body)
            failed = root / "failed"
            with self.assertRaisesRegex(ValueError, r"FIELD-000002 \(en-US\)"):
                export_html(repo, failed)
            self.assertFalse(failed.exists())
