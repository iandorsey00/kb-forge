"""Exercise local source search, original access and draft fidelity using fictional data."""

import base64
from contextlib import closing, redirect_stdout
from hashlib import sha256
from io import BytesIO, StringIO
import json
from os import utime
from pathlib import Path
import re
import shutil
import sqlite3
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.parse import urlencode

from kbforge.app import Handler, main
from kbforge.pdf import pdf_available
from kbforge.publishing import export_html
from kbforge.repository import Repository, initialize_collection, load_article
from kbforge.source_catalog import SourceCatalog
from kbforge.importing import MAX_SOURCE
from test_docx_import import PANDOC, fictional_complex_docx
from test_inventory_migration import INVENTORY
from test_pdf_import import PDF_TOOLS, fictional_pdf


def vector_pdf():
    from reportlab.pdfgen.canvas import Canvas

    output = BytesIO()
    canvas = Canvas(output, pagesize=(400, 240))
    canvas.setTitle("Fictional Signal Diagram")
    canvas.setStrokeColorRGB(1, 0, 0)
    canvas.setLineWidth(4)
    canvas.rect(23, 92, 114, 65)
    canvas.rect(262, 92, 114, 65)
    canvas.setStrokeColorRGB(0, 0, 1)
    canvas.line(140, 120, 250, 120)
    canvas.lines([(240, 130, 250, 120), (240, 110, 250, 120)])
    canvas.drawString(38, 123, "Fictional sensor")
    canvas.drawString(278, 123, "Fictional relay")
    canvas.showPage()
    canvas.save()
    return output.getvalue()


class SourceCatalogFixture:
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.collection = self.root / "collection"
        self.inventory = self.root / "inventory.sqlite"
        self.roots = [self.root / "Fictional Manuals", self.root / "Fictional Reference"]
        self.profile = self.root / "private"
        initialize_collection(self.collection, "Fictional Collection", "DOC", 4, "en-US")
        self.repo = Repository(self.collection)
        self.enterContext(patch("kbforge.source_catalog.user_config_directory", return_value=self.profile))
        self.enterContext(patch("kbforge.document_batches.user_config_directory", return_value=self.profile))
        self.catalog = SourceCatalog(self.repo)
        self.db = self.enterContext(closing(sqlite3.connect(self.inventory)))
        self.db.executescript(INVENTORY)
        for number, root in enumerate(self.roots, 1):
            root.mkdir()
            self.db.execute("INSERT INTO roots VALUES (?, ?)", (number, str(root)))
            self.db.execute("INSERT INTO scans VALUES (?, ?, 'complete')", (number, number))
        self.db.execute("INSERT INTO duplicate_check_runs VALUES (1)")
        self.next_id = 1

    def source(self, name, data, *, root=0, duplicate=None):
        path = self.roots[root] / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if data is None:
            with path.open("wb") as stream:
                stream.truncate(MAX_SOURCE + 1)
        else:
            path.write_bytes(data)
        stat = path.stat()
        file_id = self.next_id
        self.next_id += 1
        with self.db:
            file = (file_id, str(path), path.suffix, stat.st_size)
            self.db.execute("INSERT INTO files VALUES (?, ?, ?, ?, ?)", (*file, stat.st_mtime_ns))
            self.db.execute("INSERT INTO locations VALUES (?, ?, ?, ?)", (root + 1, file_id, name, root + 1))
            if duplicate:
                self.db.execute("INSERT INTO duplicate_candidates VALUES (?, ?, ?, ?)", file)
                self.db.execute("INSERT INTO duplicate_check_results VALUES (?, 1, ?, ?, ?)",
                                (file_id, sha256(duplicate).hexdigest(), stat.st_size, stat.st_mtime_ns))
        return path

    def index(self, *options, roots=None, code=0):
        root_options = [field for root in (self.roots if roots is None else roots)
                        for field in ("--source-root", str(root))]
        with redirect_stdout(StringIO()) as output:
            result = main(["source-catalog", str(self.collection), "index", "--inventory", str(self.inventory),
                           *root_options, *map(str, options)])
        self.assertEqual(result, code, output.getvalue())
        return json.loads(output.getvalue()) if output.getvalue() else {}

    def request(self, endpoint, form=None, *, status=200, remote=False, cross_site=False):
        class InMemoryHandler(Handler):
            def setup(handler):
                handler.rfile = BytesIO(raw)
                handler.wfile = BytesIO()

            def finish(handler):
                handler.response = handler.wfile.getvalue()

            def log_message(handler, *args):
                pass

        host = "192.0.2.12" if remote else "127.0.0.1"
        server = SimpleNamespace(server_address=(host, 8765), server_port=8765)
        headers = f"Host: {host}:8765\r\n"
        if cross_site:
            headers += "Sec-Fetch-Site: cross-site\r\n"
        data = b""
        if form is not None:
            data = urlencode({"_token": "fixture-token", **form}, doseq=True).encode()
            headers += (f"Origin: http://{host}:8765\r\nContent-Length: {len(data)}\r\n"
                        "Content-Type: application/x-www-form-urlencoded\r\n")
        method = "POST" if form is not None else "GET"
        raw = f"{method} {endpoint} HTTP/1.1\r\n{headers}\r\n".encode() + data
        handler = InMemoryHandler(self.repo, "fixture-token", None, (host, 40000), server)
        headers, body = handler.response.split(b"\r\n\r\n", 1)
        self.assertTrue(headers.startswith(f"HTTP/1.0 {status} ".encode()), body[:512])
        return headers, body

    def record(self, query):
        with self.catalog.connect() as db:
            records, count = self.catalog.records(db, query)
        self.assertEqual(count, 1)
        return records[0]["id"]


class SourceCatalogTest(SourceCatalogFixture, unittest.TestCase):
    def test_full_inventory_keeps_distinct_sources_and_all_locations(self):
        for index in range(229):
            suffix = {220: ".doc", 221: ".docm", 223: ".pdf", 225: ".xls", 226: ".pdf", 227: ".pdf"}.get(index, ".docx")
            data = f"Fictional unique bytes {index}".encode() if index != 222 else None
            prefix = f"F{index:03}"
            path = self.source(prefix + suffix, data, duplicate=data if index < 65 else None)
            if index < 65:
                self.source(prefix + "-copy" + suffix, data, duplicate=data, root=1)
                if index < 2:
                    self.source(prefix + "-alias" + suffix, data, duplicate=data, root=1)
            if index == 223:
                path.unlink()
            if index == 224:
                path.write_bytes(b"Changed after the source scan")
        inventory_before = self.inventory.read_bytes()
        converted = []

        def extract(path, filename, ocr):
            converted.append(filename)
            if filename == "F001.docx" and converted.count(filename) == 1:
                with self.catalog.connect() as db:
                    self.assertEqual(self.catalog.records(db, "F001-alias")[1], 1)
                raise KeyboardInterrupt
            if filename == "F227.pdf":
                raise ValueError("Fictional extraction failed")
            return None, "", "Identical searchable phrase.", "partial" if filename == "F226.pdf" else "full", "standard", []

        with patch("kbforge.source_catalog.extract", side_effect=extract):
            self.index(code=130)
            result = self.index()
            self.assertEqual(converted.count("F000.docx"), 1)
            self.assertEqual(converted.count("F001.docx"), 2)
            self.assertEqual(result["fresh_scan_changes"], {"new_paths": 0, "removed_paths": 0, "updated_paths": 0})
            self.source("Additional-fictional.docx", b"New inventory entry")
            second = self.index()
            self.assertEqual(second["fresh_scan_changes"]["new_paths"], 1)
        self.assertEqual(result["records"], 229)
        self.assertEqual(result["original_paths"], 296)
        self.assertEqual(result["coverage"], {"full": 221, "partial": 1, "metadata": 7})
        self.assertEqual(result["unavailable_paths"], 2)
        self.assertEqual(result["path_status"], {"available": 294, "missing": 1, "changed": 1})
        self.assertNotEqual(self.inventory.read_bytes(), inventory_before)  # Only the test's fresh scan changed it.
        self.assertEqual(len(list(self.repo.scan())), 0)
        self.assertEqual(self.record("F000-copy"), self.record("F000-alias"))
        self.assertNotEqual(self.record("F000-copy"), self.record("F001-alias"))
        with self.catalog.connect() as db:
            self.assertEqual(self.catalog.records(db, "identical searchable phrase")[1], 223)
        filtered = self.request("/sources?coverage=metadata&location_status=missing")[1]
        self.assertIn(b"1 matching sources", filtered)
        self.assertIn(b"F223.pdf", filtered)
        self.assertNotIn(b"F225.xls", filtered)
        self.assertIn(b"Metadata only", self.request(f"/sources?record={self.record('F220.doc')}")[1])

    def test_original_access_stays_on_approved_roots_and_local_workspace(self):
        present = self.source("Fictional.doc", b"Fictional Word original")
        self.source("Outside.doc", b"Unapproved original", root=1)
        before = self.inventory.read_bytes()
        self.index(roots=self.roots[:1])
        self.assertEqual(self.inventory.read_bytes(), before)
        first = self.record("fictional.doc")
        outside = self.record("outside.doc")
        headers, data = self.request(f"/sources/original?record={first}")
        self.assertIn(b"application/msword", headers)
        self.assertIn(b"attachment", headers)
        self.assertEqual(data, present.read_bytes())
        self.request(f"/sources/original?record={outside}", status=400)
        self.request(f"/sources/original?record={first}", remote=True, status=404)
        self.request("/sources", cross_site=True, status=404)
        self.assertNotIn(b"/sources", self.request("/catalog", remote=True)[1])
        before = present.stat()
        present.write_bytes(b"X" + data[1:])
        utime(present, ns=(before.st_atime_ns, before.st_mtime_ns))
        self.assertIn(b"bytes changed", self.request(f"/sources/original?record={first}", status=400)[1])
        self.assertEqual(self.index(roots=self.roots[:1])["path_status"]["changed"], 1)
        present.write_bytes(data)
        utime(present, ns=(before.st_atime_ns, before.st_mtime_ns))
        self.index(roots=self.roots[:1])
        present.write_bytes(b"Changed content")
        self.assertIn(b"changed after indexing", self.request(f"/sources/original?record={first}", status=400)[1])
        if hasattr(present, "symlink_to"):
            present.unlink()
            try:
                present.symlink_to(self.roots[1] / "Outside.doc")
            except OSError:
                return  # Windows may restrict creation of symlinks in the test account.
            self.assertNotIn(b"Unapproved original", self.request(f"/sources/original?record={first}", status=400)[1])

    @unittest.skipUnless(PANDOC and PDF_TOOLS and pdf_available() and shutil.which("pdftoppm"),
                         "Pandoc and PDF tools required for the real synthetic fixtures")
    def test_vector_preview_fidelity_review_and_optional_article_links(self):
        from PIL import Image

        diagram = self.source("Fictional-Signal.pdf", vector_pdf())
        ordinary = self.source("Fictional-Guide.pdf",
                               fictional_pdf(text_pages=(("Prime the fictional pump before power on.",),)))
        scan = self.source("Fictional-Scan.pdf", fictional_pdf(text_pages=(), scanned=True))
        word = self.roots[0] / "Fictional-Layout.docx"
        fictional_complex_docx(word, nested=True)
        self.source(word.name, word.read_bytes())
        originals = {path: path.read_bytes() for path in (diagram, ordinary, word, scan)}
        inventory = self.inventory.read_bytes()
        subset = self.index("--file-id", 1, "--file-id", 2, "--file-id", 4)
        self.assertEqual(subset["original_paths"], 3)
        pilot_diagram = self.record("Fictional Signal Diagram")
        result = self.index()
        self.assertEqual(result["original_paths"], 4)
        self.assertEqual(result["fresh_scan_changes"]["new_paths"], 1)
        self.assertEqual(self.inventory.read_bytes(), inventory)
        self.assertEqual(list(self.repo.scan()), [])
        diagram_id = self.record("Fictional Signal Diagram")
        self.assertEqual(diagram_id, pilot_diagram)
        plain_id = self.record("prime the fictional pump")
        word_id = self.record("Meridian")
        scan_id = self.record("Fictional-Scan.pdf")
        scan_detail = self.request(f"/sources?record={scan_id}")[1]
        self.assertIn(b"Metadata only", scan_detail)
        self.assertIn(b"Fictional document test", scan_detail)
        self.assertIn(b"Full text", self.request("/sources?q=fictional+sensor")[1])
        detail = self.request(f"/sources?record={diagram_id}")[1]
        self.assertIn(b"vector graphics", detail)
        self.assertIn(b"Compare layout or graphics", detail)
        self.assertIn(b"Compare converted tables", self.request(f"/sources?record={word_id}")[1])
        with self.catalog.connect() as db:
            location = self.catalog.location(db, diagram_id)["id"]
            original_across_paths = {Path(row["original_path"]) for key in (diagram_id, plain_id, word_id, scan_id)
                                     for row in self.catalog.locations(db, key)}
            self.assertEqual(original_across_paths, set(originals))
        _, preview = self.request(f"/sources/page?record={diagram_id}&location={location}&page=1")
        png = Image.open(BytesIO(base64.b64decode(re.search(rb"data:image/png;base64,([^\"]+)", preview)[1]))).convert("RGB")
        pixels = png.getcolors(maxcolors=png.width * png.height)
        self.assertTrue(any(red > 200 and green < 70 and blue < 70 for _, (red, green, blue) in pixels))
        self.assertTrue(any(blue > 200 and red < 70 and green < 70 for _, (red, green, blue) in pixels))
        for key, path in ((diagram_id, diagram), (plain_id, ordinary), (word_id, word), (scan_id, scan)):
            self.assertEqual(self.request(f"/sources/original?record={key}")[1], originals[path])
            self.assertEqual(path.read_bytes(), originals[path])

        fields = {"record": diagram_id, "title": "Reviewed diagram notes", "owner": "Fictional Team",
                  "language": "en-US", "type": "article", "body": "Consult the original for diagram shapes."}
        _, review = self.request("/sources/review", {**fields, "action": "preview"})
        self.assertIn(b"vector graphics", review)
        signature = re.search(rb'name="signature" value="([^"]+)"', review)[1].decode()
        approved = {**fields, "action": "apply", "signature": signature, "confirm": "yes"}
        self.request("/sources/review", approved, status=400)
        self.assertEqual(list(self.repo.scan()), [])
        self.request("/sources/review", {**approved, "acknowledge": "yes"}, status=303)
        self.request("/sources/review", {**approved, "acknowledge": "yes"}, status=303)
        path, = [path for path, _, _, _ in self.repo.scan()]
        self.assertEqual(load_article(path)[0]["status"], "draft")
        self.request("/sources", {"record": plain_id, "article": path.parent.name, "language": "en-US"}, status=303)
        self.index()
        with self.catalog.connect() as db:
            records = db.execute("SELECT record_id FROM article_links ORDER BY record_id").fetchall()
            self.assertEqual({row[0] for row in records}, {diagram_id, plain_id})
            self.assertEqual(self.catalog.records(db)[1], 4)

        site = self.root / "public"
        export_html(self.repo, site, include_pdfs=False)
        self.assertFalse(any(path.name in {"sources.sqlite", "Fictional-Signal.pdf", "Fictional-Layout.docx"}
                             for path in site.rglob("*")))
        public_text = "\n".join(path.read_text(encoding="utf-8") for path in site.rglob("*.html"))
        self.assertNotIn("Fictional Manuals", public_text)
        self.assertNotIn("Prime the fictional pump", public_text)
