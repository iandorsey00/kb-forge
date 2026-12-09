"""Regression coverage for passive SVG and portable, offline technical diagrams."""

import base64
from io import BytesIO
from pathlib import Path
import re
import shutil
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from kbforge.backup import backup_collections
from kbforge.diagrams import chrome_path, diagram_png, diagram_prefix, render_mermaid, render_svg
from kbforge.package import export_packages, import_package
from kbforge.pdf import export_pdf, pdf_available
from kbforge.publishing import export_html, render_body
from kbforge.repository import Repository, load_article, save_article, write_json
from kbforge.svg import SVG_NS, sanitize_svg

EXAMPLE = Path(__file__).resolve().parents[1] / "example"
FIXTURES = Path(__file__).with_name("fixtures") / "diagrams"
DIAGRAMS_AVAILABLE = bool(
    shutil.which("node") and chrome_path()
    and (diagram_prefix() / "node_modules/mermaid/package.json").is_file()
    and (diagram_prefix() / "node_modules/puppeteer-core/package.json").is_file()
)
FENCE = chr(96) * 3

UNSAFE = b"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 200 100" onload="active()">
    <style>@import "https://blocked.invalid/font"; .panel {fill:red;stroke:url(https://blocked.invalid/stroke)}</style>
    <script>active()</script>
    <foreignObject><body><iframe src="https://blocked.invalid/frame"/></body></foreignObject>
    <a href="javascript:active()"><rect class="panel" width="100" height="70"/></a>
    <use href="file:///blocked.svg#element"/>
    <use href="#local"/>
    <image href="https://blocked.invalid/image" width="40" height="40"/>
    <rect id="local" style="fill:url(#paint);stroke:u\\72l(https://blocked.invalid/css)" width="20" height="20"/>
    <animate attributeName="x" to="50" dur="2s"/>
</svg>"""


class DiagramTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        collection = self.root / "collection"
        shutil.copytree(EXAMPLE, collection)
        self.repo = Repository(collection)
        self.path = self.repo.article_path("FIELD-000001", "en-US")
        self.svg = self.path.parent / "assets" / "cabinet.svg"
        shutil.copyfile(FIXTURES / "cabinet.svg", self.svg)

    def set_article(self, body):
        metadata, _ = load_article(self.path)
        metadata.pop("related", None)
        save_article(self.path, metadata, body)

    def test_configuration_paths_resolve_only_the_needed_home(self):
        from kbforge.diagrams import DiagramUnavailable, diagram_status, settings_path

        directory = Path(self.enterContext(TemporaryDirectory()))
        with patch("kbforge.diagrams.sys.platform", "win32"):
            with patch("kbforge.diagrams.Path.home", side_effect=RuntimeError("No home")) as home:
                with patch.dict("os.environ", {"LOCALAPPDATA": str(directory)}, clear=True):
                    self.assertEqual(settings_path(), directory / "KBForge" / "diagrams.json")
                with patch.dict("os.environ", {"KBFORGE_DIAGRAM_CONFIG": str(directory / "图示.json")}, clear=True):
                    self.assertEqual(settings_path(), directory / "图示.json")
                home.assert_not_called()
                with patch.dict("os.environ", {}, clear=True):
                    with self.assertRaisesRegex(DiagramUnavailable, "KBFORGE_DIAGRAM_CONFIG"):
                        settings_path()
                    self.assertIn("Cannot resolve", diagram_status()["Configuration"])
            with patch.dict("os.environ", {"USERPROFILE": str(directory)}, clear=True):
                with patch("kbforge.diagrams.Path.home", return_value=directory):
                    self.assertEqual(settings_path(), directory / "AppData/Local/KBForge/diagrams.json")
        with patch("kbforge.diagrams.sys.platform", "linux"), patch.dict(
            "os.environ", {"XDG_CONFIG_HOME": str(directory)}, clear=True
        ), patch("kbforge.diagrams.Path.home", side_effect=RuntimeError("No home")):
            self.assertEqual(settings_path(), directory / "kbforge/diagrams.json")

    def test_passive_svg_retains_geometry_and_only_local_references(self):
        vector = sanitize_svg(UNSAFE)
        self.assertEqual((vector.width, vector.height), (200, 100))
        root = ET.fromstring(vector.data)
        all_tags = {node.tag.rsplit("}", 1)[-1] for node in root.iter()}
        self.assertTrue({"svg", "g", "rect", "image", "use"} <= all_tags)
        self.assertTrue({"script", "a", "animate", "foreignObject", "iframe"}.isdisjoint(all_tags))
        self.assertNotIn("onload", root.attrib)
        text = vector.data.decode()
        self.assertIn("url(#paint)", text)
        self.assertIn('href="#local"', text)
        png = base64.b64encode((self.svg.parent / "input-selector.png").read_bytes()).decode()
        disguised = base64.b64encode(b"<svg><script>active()</script></svg>").decode()
        embedded = sanitize_svg(
            f'<svg viewBox="0 0 20 10"><image href="data:image/png;base64,{png}"/>'
            f'<image href="data:image/png;base64,{disguised}"/></svg>'.encode()
        ).data
        self.assertEqual(embedded.count(b"data:image/png;base64,"), 1)
        self.assertNotIn(disguised.encode(), embedded)
        for marker in ("blocked.invalid", "javascript:", "file://", "@import"):
            self.assertNotIn(marker, text)
        cabinet = sanitize_svg(self.svg.read_bytes())
        self.assertAlmostEqual(cabinet.width / cabinet.height, 2)
        self.assertIn("机柜甲", cabinet.data.decode())
        self.assertIn("marker-end:url(#arrow)", cabinet.data.decode())
        self.assertIn('href="#port"', cabinet.data.decode())

    def test_svg_upload_preserves_original_and_rejects_malformed_xml(self):
        relative = self.repo.store_image("FIELD-000001", "Unsafe example.SVG", UNSAFE)
        asset = self.path.parent / relative
        self.assertEqual(asset.read_bytes(), UNSAFE)
        html = render_body(self.repo, self.path, f"![Example diagram]({relative}){{width=60%}}")
        encoded = re.search(r"data:image/svg\+xml;base64,([A-Za-z0-9+/=]+)", html)[1]
        self.assertEqual(base64.b64decode(encoded), sanitize_svg(UNSAFE).data)
        self.assertIn('alt="Example diagram"', html)
        self.assertIsNotNone(re.search(r"width:\s*60(?:\.0+)?%", html))
        for invalid, error in (
            (b"<svg><g>", "Invalid SVG XML"),
            (b"<!DOCTYPE svg [<!ENTITY external SYSTEM 'file:///blocked.svg'>]><svg/>", "entity declarations"),
            (b'<svg viewBox="0 0 0 70"/>', "positive size"),
        ):
            with self.subTest(invalid=invalid), self.assertRaisesRegex(ValueError, error):
                self.repo.store_image("FIELD-000001", "unusable.svg", invalid)
        self.assertFalse((asset.parent / "unusable.svg").exists())
        asset.write_bytes(b"<svg><g>")
        self.set_article(f"## Symptoms\n\n![Example]({relative})\n\n## Procedure\n\n## Verification")
        self.assertIn("Invalid SVG XML", render_body(self.repo, self.path, load_article(self.path)[1]))
        self.assertTrue(any(level == "Error" and "Invalid SVG XML" in message
                            for level, _, message in self.repo.validate(only_id="FIELD-000001")))

    def test_source_transfers_without_a_diagram_renderer(self):
        body = (FIXTURES / "article.md").read_text(encoding="utf-8")
        self.set_article(body)
        archive = self.root / "portable.zip"
        export_packages(self.repo, archive, article_id="FIELD-000001")
        extracted = self.root / "unpacked"
        with ZipFile(archive) as source:
            source.extractall(extracted)
        destination = self.root / "imported"
        shutil.copytree(EXAMPLE, destination)
        shutil.rmtree(destination / "articles" / "FIELD-000001")
        write_json(destination / "registry" / "ids.yaml", {})
        # The sample translation links to the included addendum, available in the destination.
        with patch("kbforge.diagrams.chrome_path", return_value=None):
            render_mermaid.cache_clear()
            article_id, warnings = import_package(Repository(destination), extracted / "markdown/FIELD-000001")
        self.assertEqual(article_id, "FIELD-000001")
        self.assertTrue(any(level == "Warning" and "Node.js" in message for level, _, message in warnings))
        imported = destination / "articles" / article_id
        self.assertEqual((imported / "en-US.md").read_bytes(), self.path.read_bytes())
        self.assertEqual((imported / "assets/cabinet.svg").read_bytes(), self.svg.read_bytes())
        backup = self.root / "backup.zip"
        self.assertEqual(backup_collections(destination, backup), 1)
        with ZipFile(backup) as source:
            source.extractall(self.root / "restored")
        restored = Repository(self.root / "restored" / destination.name)
        self.assertEqual(restored.article_path(article_id, "en-US").read_bytes(), self.path.read_bytes())
        self.assertEqual(restored.path("articles", article_id, "assets", "cabinet.svg").read_bytes(), self.svg.read_bytes())

    @unittest.skipUnless(DIAGRAMS_AVAILABLE, "Install the pinned local diagram dependencies and Chrome.")
    def test_mermaid_syntax_and_untrusted_configuration(self):
        body = FENCE + "mermaid\nflowchart TD\n  A[unfinished\n" + FENCE
        saved = self.path.read_bytes()
        rendered = render_body(self.repo, self.path, body)
        self.assertIn("diagram-error", rendered)
        self.assertIn("Mermaid diagram:", rendered)
        self.assertIn("unfinished", rendered)
        self.assertEqual(self.path.read_bytes(), saved)
        with self.assertRaisesRegex(ValueError, "Mermaid diagram"):
            render_body(self.repo, self.path, body, strict_diagrams=True)
        with self.assertRaisesRegex(ValueError, "configuration directives"):
            render_mermaid('%%{init: {"securityLevel":"loose"}}%%\nflowchart TD\n A --> B')
        svg = render_mermaid(
            'flowchart TD\n A[Indicator] --> B[Check]\n click A "https://blocked.invalid/"'
        ).data
        self.assertNotIn(b"blocked.invalid", svg)
        self.assertFalse(any(element.tag == f"{{{SVG_NS}}}a" for element in ET.fromstring(svg).iter()))

    @unittest.skipUnless(DIAGRAMS_AVAILABLE and pdf_available(), "Install the pinned diagram and PDF dependencies.")
    def test_html_and_pdf_render_every_diagram_with_raster_alongside(self):
        from PIL import Image
        from pypdf import PdfReader

        body = (FIXTURES / "article.md").read_text(encoding="utf-8")
        self.set_article(body)
        site = self.root / "site"
        export_html(self.repo, site, include_pdfs=True)
        folder = site / "articles/FIELD-000001"
        html = (folder / "en-US.html").read_text(encoding="utf-8")
        self.assertEqual(html.count("data:image/svg+xml;base64,"), 6)
        self.assertIn("data:image/png;base64,", html)
        self.assertIn("Fictional diagnostic sequence", html)
        self.assertIsNotNone(re.search(r"width:\s*70(?:\.0+)?%", html))
        reader = PdfReader(folder / "en-US.pdf", strict=True)
        images = [image.image for page in reader.pages for image in page.images if max(image.image.size) == 2880]
        self.assertEqual(len(images), 6)
        vector = render_svg(self.svg)
        raster = Image.open(BytesIO(diagram_png(vector)))
        self.assertEqual(raster.size, (2880, 1440))
        self.assertTrue(any(image.size == raster.size for image in images))
        self.assertIn("Cabinet array", " ".join(page.extract_text() for page in reader.pages))
        archive = self.root / "with-pdf.zip"
        export_packages(self.repo, archive, article_id="FIELD-000001", include_pdfs=True)
        with ZipFile(archive) as package:
            self.assertEqual(package.read("markdown/FIELD-000001/assets/cabinet.svg"), self.svg.read_bytes())
            self.assertEqual(package.read("markdown/FIELD-000001/en-US.md"), self.path.read_bytes())
            self.assertTrue(package.read("pdf/FIELD-000001/en-US.pdf").startswith(b"%PDF"))
        self.repo.config["branding"]["logo"] = "diagram.svg"
        shutil.copyfile(self.svg, self.repo.path("branding", "diagram.svg"))
        themed = PdfReader(BytesIO(export_pdf(self.repo, self.path)))
        self.assertIn((2880, 1440), [image.image.size for image in themed.pages[0].images])
