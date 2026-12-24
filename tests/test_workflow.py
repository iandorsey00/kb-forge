from contextlib import redirect_stdout
import base64
import hashlib
import json
from io import BytesIO, StringIO
from pathlib import Path
import re
import shutil
import tempfile
import threading
import unittest
from urllib.parse import parse_qs, urlencode
from types import SimpleNamespace
from unittest.mock import patch
from zipfile import ZipFile

from kbforge.app import Handler, main
from kbforge.migrate import migrate_articles
from kbforge.package import export_packages, import_package
from kbforge.pdf import pdf_available
from kbforge.publishing import branded_article, export_html
from kbforge.renumber import renumber
from kbforge.repository import (
    Repository,
    initialize_collection,
    load_article,
    save_article,
    write_json,
)

EXAMPLE = Path(__file__).resolve().parents[1] / "example"


class WorkflowTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / "collection"
        shutil.copytree(EXAMPLE, self.root)
        self.repo = Repository(self.root)

    def test_web_contents_follow_article_headings(self):
        article = self.repo.article_path("FIELD-000001", "en-US")
        metadata, _ = load_article(article)
        body = (
            "## Table of Contents\n\n- [Old section](#old-section)\n\n"
            "## Setup\n\nFirst section.\n\n"
            "## Setup\n\nSecond section.\n\n"
            "## [Network & storage](https://example.com)\n\n"
            "### Extra detail\n\nFurther instructions.\n"
        )
        save_article(article, metadata, body)
        source = article.read_bytes()
        chinese = self.repo.article_path("FIELD-000001", "zh-CN")
        zh_metadata, _ = load_article(chinese)
        save_article(chinese, zh_metadata, "## 网络配置\n\n配置步骤。\n")

        output = self.root.parent / "html"
        export_html(self.repo, output, include_pdfs=False)
        for language, path in (("en-US", article), ("zh-CN", chinese)):
            static = output / "articles" / "FIELD-000001" / f"{language}.html"
            for html in (branded_article(self.repo, path), static.read_text(encoding="utf-8")):
                navigation = re.search(r'<nav class="publication-contents".*?</nav>', html)[0]
                self.assertNotIn("Old section", html)
                if language == "en-US":
                    self.assertIn('href="#setup">Setup</a>', navigation)
                    self.assertIn('href="#setup-1">Setup</a>', navigation)
                    self.assertIn('>Network &amp; storage</a>', navigation)
                    self.assertIn('id="setup-1"', html)
                    self.assertNotIn("Extra detail", navigation)
                    self.assertIn("Extra detail", html)
                else:
                    self.assertIn('aria-label="目录"', navigation)
                    self.assertIn('href="#%E7%BD%91%E7%BB%9C%E9%85%8D%E7%BD%AE"', navigation)
                    self.assertIn('id="网络配置"', html)
        self.assertEqual(article.read_bytes(), source)

        self.repo.config.setdefault("publishing", {})["toc_depth"] = 0
        html = branded_article(self.repo, article)
        self.assertNotIn("publication-contents", html)
        self.assertIn("Old section", html)

    def test_catalog_paginates_filtered_editions_and_keeps_view(self):
        metadata, body = load_article(self.repo.article_path("FIELD-000001", "en-US"))
        for number in range(20, 48):
            key = f"FIELD-{number:06d}"
            article = self.repo.article_path(key, "en-US")
            article.parent.mkdir()
            save_article(article, {**metadata, "id": key, "title": f"Pagination fixture {number}"}, body)
        pages = []
        handler = SimpleNamespace(repo=self.repo, form_token=lambda: "",
                                  page=lambda title, html: pages.append(html))
        filters = {"q": "pagination fixture", "group": "language", "sort": "number-desc",
                   "columns": "owner", "view": "table"}
        Handler.catalog(handler, filters)
        self.assertIn("1–25 of 28 editions", pages[0])
        self.assertEqual(pages[0].count('class="catalog-select"'), 25)
        self.assertIn("Pagination fixture 47", pages[0])
        self.assertNotIn("Pagination fixture 20", pages[0])
        link = re.search(r'href="/catalog\?([^"]+)" rel="next"', pages[0])[1].replace("&amp;", "&")
        params = {key: item[0] for key, item in parse_qs(link).items()}
        self.assertEqual(params, {**filters, "page": "2"})
        Handler.catalog(handler, {**params, "page": "88"})
        self.assertIn("26–28 of 28 editions", pages[1])
        self.assertIn("Page 2 of 2", pages[1])
        self.assertIn('aria-current="page" aria-label="Page 2"', pages[1])
        self.assertIn('aria-label="Page 1"', pages[1])
        jump = pages[1].split('class="catalog-page-jump"', 1)[1].split("</form>", 1)[0]
        self.assertIn('type="number" min="1" max="2"', jump)
        for key, value in filters.items():
            self.assertIn(f'type="hidden" name="{key}" value="{value}"', jump)
        self.assertIn("Pagination fixture 20", pages[1])
        self.assertEqual(pages[1].count('class="catalog-select"'), 3)

    def test_article_logo_can_replace_visible_name_and_details_remain_labeled(self):
        path = self.repo.article_path("FIELD-000001", "en-US")
        metadata, body = load_article(path)
        metadata.update(author="Fictional author", source_revision_date="2025-03-14")
        brand = self.repo.config["branding"]
        brand.update(name="Fictional & Co.", logo="northshore-mark.png", show_name=False)
        article = branded_article(self.repo, path, article=(metadata, body))
        self.assertIn('alt="Fictional &amp; Co."', article)
        self.assertNotIn("<div>Fictional &amp; Co.</div>", article)
        self.assertIn("<dt>Author</dt><dd>Fictional author</dd>", article)
        self.assertIn("<dt>Source revision date</dt><dd>2025-03-14</dd>", article)
        self.assertIn("<dt>Article number</dt><dd>FIELD-000001</dd>", article)

        del brand["logo"]
        article = branded_article(self.repo, path, article=(metadata, body))
        self.assertIn("<div>Fictional &amp; Co.</div>", article)

    def test_invalid_custom_metadata_definitions(self):
        for name, definition in (
            ("status", {"type": "string"}),
            ("internal", {"type": "boolean", "default": "false"}),
            ("legacy_id", {"type": "integer", "default": False}),
        ):
            with self.subTest(name=name):
                config = {**self.repo.config, "metadata_fields": {name: definition}}
                write_json(self.root / "kbforge.yaml", config)
                with self.assertRaisesRegex(ValueError, name):
                    Repository(self.root)

    def test_invalid_catalog_settings(self):
        for settings, message in (
            ([], "catalog must be an object"),
            ({"default_group": []}, "catalog.default_group"),
            ({"category_aliases": {"Hardware": "Equipment"}}, "array of aliases"),
            ({"category_aliases": {"Hardware": ["Equipment"], "equipment": []}}, "more than one category"),
        ):
            with self.subTest(settings=settings):
                write_json(self.root / "kbforge.yaml", {**self.repo.config, "catalog": settings})
                with self.assertRaisesRegex(ValueError, message):
                    Repository(self.root)

    def test_article_workflow_over_http(self):
        self.repo.config["metadata_fields"] = {
            "internal": {"type": "boolean", "label": "Internal", "default": False},
            "legacy_id": {"type": "integer", "default": 0},
            "audience": {"type": "string"},
        }
        self.repo.config["catalog"] = {
            "category_aliases": {"Hardware demo": ["Demo hardware", "Demo devices"]},
        }
        write_json(self.root / "kbforge.yaml", self.repo.config)
        self.repo = Repository(self.root)
        server = SimpleNamespace(
            server_address=("127.0.0.1", 8765), server_port=8765, write_lock=threading.Lock()
        )

        class InMemoryHandler(Handler):
            """Exercise actual HTTP parsing and routing without opening a socket."""

            def setup(self):
                self.rfile = BytesIO(self.request)
                self.wfile = BytesIO()

            def finish(self):
                self.result = self.wfile.getvalue()

            def log_message(self, format, *args):
                pass

        def request(method, path, data=b"", *, binary=False, accept="*/*",
                    status=200, host=None, origin=None):
            host = host if host is not None else f"{server.server_address[0]}:8765"
            origin_header = f"Origin: {origin}\r\n" if origin else ""
            raw = (
                f"{method} {path} HTTP/1.1\r\nHost: {host}\r\n"
                f"{origin_header}Content-Length: {len(data)}\r\n"
                f"Accept: {accept}\r\n"
                "Content-Type: application/x-www-form-urlencoded\r\n\r\n"
            ).encode() + data
            handler = InMemoryHandler(
                self.repo, "test-token", raw, ("127.0.0.1", 12345), server
            )
            raw_headers, body = handler.result.split(b"\r\n\r\n", 1)
            headers = raw_headers.decode()
            if headers.startswith("HTTP/1.0 303"):
                location = next(
                    line[10:]
                    for line in headers.splitlines()
                    if line.startswith("Location: ")
                )
                return request("GET", location)
            self.assertTrue(headers.startswith(f"HTTP/1.0 {status} "), body)
            return (headers, body) if binary else body.decode()

        def get(path):
            return request("GET", path)

        def post(path, **data):
            return request(
                "POST", path, urlencode({"_token": "test-token", **data}).encode()
            )

        self.assertEqual(get("/health"), "KB Forge workspace\n")
        request("GET", "/health", host="other.example.org", status=400)
        request("POST", "/preview", b"_token=test-token", origin="https://other.example.org", status=403)
        request("POST", "/preview?_token=test-token", b"body=demo", status=403)
        server.server_address = ("192.0.2.10", 8765)
        lan_origin = "http://192.0.2.10:8765"
        preview = "/preview?id=FIELD-000001&language=en-US"
        form = urlencode({"_token": "test-token", "body": "**LAN preview**"}).encode()
        self.assertEqual(get("/health"), "KB Forge workspace\n")
        self.assertIn("Create draft", get("/create"))
        self.assertIn("Updates", get("/updates"))
        request("GET", "/create", host="127.0.0.1:8765", status=400)
        request("POST", preview, form, status=403)
        request("POST", preview, form, origin="http://wrong.example.org", status=403)
        request("POST", preview + "&_token=test-token", b"body=test", origin=lan_origin, status=403)
        result = request("POST", preview, form, origin=lan_origin)
        self.assertIn("<strong>LAN preview</strong>", result)
        server.server_address = ("127.0.0.1", 8765)
        self.assertEqual(get("/update-status"), "Updates")
        article = self.repo.article_path("FIELD-000001", "en-US")
        metadata, body = load_article(article)
        save_article(article, {**metadata, "categories": ["demo  hardware", "Hardware demo", "Setup demo"]}, body, raw_body=True)
        groups = get("/catalog?q=demo+devices&language=en-US")
        self.assertIn('<option value="categories" selected>Category</option>', groups)
        self.assertIn('<h2>Hardware demo</h2>', groups)
        self.assertIn('<h2>Setup demo</h2>', groups)
        self.assertNotIn('<h2>demo  hardware</h2>', groups)
        self.assertEqual(groups.count('href="/article?id=FIELD-000001&amp;language=en-US"'), 2)
        self.assertEqual(load_article(article)[0]["categories"][0], "demo  hardware")
        flat = get("/catalog?group=none&q=demo+devices&language=en-US")
        self.assertIn('<option value="none" selected>None</option>', flat)
        self.assertNotIn('class="catalog-group"', flat)
        self.assertEqual(flat.count('href="/article?id=FIELD-000001&amp;language=en-US"'), 1)
        publish = get("/publish?id=FIELD-000001&language=en-US")
        self.assertIn("Download Markdown package", publish)
        headers, zip_data = request("GET", "/package?id=FIELD-000001", binary=True)
        self.assertIn("Content-Type: application/zip", headers)
        with ZipFile(BytesIO(zip_data)) as archive:
            self.assertIn("markdown/FIELD-000001/zh-CN.md", archive.namelist())
        create_form = get("/create")
        self.assertIn("Create draft", create_form)
        self.assertEqual(create_form.count('class="classification-field"'), 7)
        self.assertIn('id="field-owner" name="owner" value="" required', create_form)
        self.assertIn("North America loaner cable addendum", create_form)
        self.assertIn('id="field-categories" name="categories" value=""', create_form)
        self.assertIn('&quot;Hardware demo&quot;', create_form)
        self.assertIn('&quot;Setup demo&quot;', create_form)
        self.assertIn('&quot;demo devices&quot;: &quot;Hardware demo&quot;', create_form)
        self.assertIn('Separate values with commas.', create_form)
        self.assertIn("Additional details", create_form)
        self.assertIn("Custom metadata", create_form)
        self.assertIn('Internal<select name="custom.internal">', create_form)
        self.assertIn('<option value="false" selected>False</option>', create_form)
        self.assertIn('name="custom.legacy_id" type="number" value="0"', create_form)
        existing_form = get("/edit?id=FIELD-000001&language=en-US")
        self.assertNotIn('<option value="false" selected>', existing_form)
        server.update_available = True
        self.assertEqual(get("/update-status"), "Update app…")
        settings = get("/settings")
        self.assertEqual(settings.count('href="/updates"'), 1)
        self.assertIn('class="update-available">Update app…</a>', settings)
        updates = get("/updates")
        self.assertNotIn('href="/updates"', updates)
        self.assertIn("Check for stable updates", updates)
        server.update_available = False
        editor = post(
            "/create",
            title="New field procedure",
            owner="Operations",
            language="en-US",
            type="procedure",
            tags="field-test",
            categories=" Demo devices, hardware demo, Other ",
            review_on="2030-06-01",
            **{"custom.audience": "Field technicians"},
        )
        self.assertIn("FIELD-000005", editor)
        path = self.repo.article_path("FIELD-000005", "en-US")
        metadata, body = load_article(path)
        self.assertIs(metadata["internal"], False)
        self.assertIs(type(metadata["legacy_id"]), int)
        self.assertEqual(metadata["legacy_id"], 0)
        self.assertEqual(metadata["audience"], "Field technicians")
        self.assertEqual(metadata["categories"], ["Hardware demo", "Other"])
        metadata["external_reference"] = {"id": 37}
        save_article(path, metadata, body)
        query = "?id=FIELD-000005&language=en-US"
        editor = get("/edit" + query)
        self.assertIn('src="/editor-recovery.js"', editor)
        self.assertRegex(editor, r'data-draft-key="[a-f0-9]{64}"')
        self.assertIn('name="custom.audience" type="text" value="Field technicians" form="article-editor"', editor)
        saved = path.read_bytes()
        preview = post(
            "/preview" + query,
            body="## Unsaved draft\n\n**Bold**\n\n- [ ] Open\n- [x] Done\n\n```text\n  aligned\n```",
        )
        self.assertIn("<strong>Bold</strong>", preview)
        self.assertIn('<article class="publication"', preview)
        self.assertIn("<h1>New field procedure</h1>", preview)
        self.assertIn("Unsaved draft", preview)
        self.assertEqual(preview.count('<input type="checkbox" disabled'), 2)
        self.assertIn('<pre class="text"><code>  aligned', preview)
        self.assertEqual(path.read_bytes(), saved)
        fingerprint = re.search(r'name="fingerprint" value="([a-f0-9]+)"', editor)[1]
        invalid = request(
            "POST", "/edit" + query,
            urlencode({"_token": "test-token", "fingerprint": fingerprint,
                       "classification_format": "json", "products": "{}"}).encode(),
            status=400,
        )
        self.assertIn("Invalid products list.", invalid)
        self.assertEqual(path.read_bytes(), saved)
        rendered = post(
            "/edit" + query,
            fingerprint=fingerprint,
            title="New field procedure",
            owner="Operations",
            type="procedure",
            status="published",
            classification_format="json",
            tags=json.dumps(["field-test", "FIELD-TEST"]),
            categories=json.dumps(["Demo devices", "Hardware demo", "Other"]),
            products=json.dumps(["Monitor, 75 inch"]),
            related=json.dumps(["FIELD-000002", "FIELD-000001", "FIELD-000002"]),
            review_on="2030-06-01",
            body="## Purpose\n\nShow a table.\n\n## Steps\n\n| A | B |\n|---|---|\n| 1 | 2 |",
            **{"custom.internal": "", "custom.legacy_id": "37"},
        )
        self.assertIn("<table>", rendered)
        metadata, body = load_article(path)
        self.assertNotIn("internal", metadata)
        self.assertEqual(metadata["legacy_id"], 37)
        self.assertEqual(metadata["audience"], "Field technicians")
        self.assertEqual(metadata["external_reference"], {"id": 37})
        self.assertEqual(metadata["tags"], ["field-test"])
        self.assertEqual(metadata["categories"], ["Hardware demo", "Other"])
        self.assertEqual(metadata["products"], ["Monitor, 75 inch"])
        self.assertEqual(metadata["related"], ["FIELD-000002", "FIELD-000001"])
        save_article(path, {**metadata, "legacy_id": True}, body)
        self.assertIn(
            (
                "Error",
                "articles/FIELD-000005/en-US.md",
                "Set legacy_id to type integer or remove it.",
            ),
            self.repo.validate(only_id="FIELD-000005"),
        )
        save_article(path, metadata, body)
        image = (
            EXAMPLE / "articles/FIELD-000001/assets/input-selector.png"
        ).read_bytes()
        data = base64.b64encode(image).decode()
        for _ in range(2):
            post(
                "/image" + query,
                filename="My Screenshot.PNG",
                image=data,
                alt="Example screen",
            )
        self.assertIn("New field procedure", get("/catalog?q=field-test"))
        descending = get("/catalog?language=en-US&group=none&sort=number-desc")
        self.assertLess(descending.index("FIELD-000005"), descending.index("FIELD-000001"))
        self.assertIn("New field procedure", get("/catalog?q=show+a+table"))
        self.assertNotIn("New field procedure", get("/catalog?q=unmatched"))
        published = get("/publish" + query)
        self.assertIn("Northshore Field Services", published)
        self.assertIn("data:image/png;base64,", published)
        self.assertNotIn("Print or save as PDF", published)
        if pdf_available():
            self.assertIn('target="_blank" rel="noopener"', published)
            self.assertIn("&amp;download=1", published)
            headers, pdf = request("GET", "/pdf" + query + "&download=1", binary=True)
            self.assertIn("Content-Disposition: attachment;", headers)
            self.assertIn("FIELD-000005%20New%20field%20procedure.pdf", headers)
            self.assertTrue(pdf.startswith(b"%PDF-"))
        self.assertNotIn("FIELD-000005", get("/validate"))
        self.assertEqual(load_article(path)[0]["revision"], 3)
        self.assertIn("![Example screen](assets/my-screenshot-2.png)", path.read_text(encoding="utf-8"))
        self.assertEqual(
            (path.parent / "assets/my-screenshot-2.png").read_bytes(), image
        )
        saved = path.read_bytes()
        attached = post(
            "/image" + query,
            insert="draft",
            filename="Draft.png",
            image=data,
            alt="Draft screenshot",
            width="60",
        )
        self.assertEqual(
            json.loads(attached)["markdown"],
            "![Draft screenshot](assets/draft.png){width=60%}",
        )
        self.assertEqual(path.read_bytes(), saved)
        self.assertEqual((path.parent / "assets/draft.png").read_bytes(), image)
        editor = get("/edit" + query)
        self.assertIn('data-asset="draft.png"', editor)
        self.assertIn('target="_blank" rel="noopener">View article', editor)
        for width in ("200", "200px"):
            pixel_preview = post("/preview" + query, body=f"![Draft](assets/draft.png){{width={width}}}")
            self.assertIn('width="200"', pixel_preview)
        invalid_body = "![Draft](assets/draft.png){width=bad}"
        self.assertIn("<img", post("/preview" + query, body=invalid_body))
        stale = request(
            "POST", "/edit" + query,
            urlencode({"_token": "test-token", "fingerprint": "stale", "body": invalid_body}).encode(),
            accept="text/plain", status=400,
        )
        self.assertIn("The file changed since you opened it.", stale)
        self.assertEqual(path.read_bytes(), saved)
        significant = "\n\n    Leading indented code\n\nA line with two spaces  \nAnother line\n"
        metadata, _ = load_article(path)
        save_article(path, metadata, significant, raw_body=True)
        fingerprint = hashlib.sha256(path.read_bytes()).hexdigest()
        raw = request(
            "POST", "/edit" + query,
            urlencode({
                "_token": "test-token", "fingerprint": fingerprint,
                "title": "Renamed field procedure", "owner": metadata["owner"],
                "type": metadata["type"], "status": metadata["status"],
                "tags": "field-test", "review_on": metadata["review_on"],
                "body": significant.removeprefix("\n").replace("\n", "\r\n"),
            }).encode(),
            accept="text/plain",
        )
        self.assertTrue(raw.startswith("/article?"))
        self.assertEqual(load_article(path)[1], significant)
        chinese = get("/publish?id=FIELD-000001&language=zh-CN")
        self.assertIn("处理会议室显示屏无信号的问题", chinese)
        self.assertRegex(chinese, re.compile(r'lang="zh-CN".*?修订版', re.S))
        server.restart_required = True
        self.assertEqual(get("/update-status"), "Restart app")
        self.assertIn("Update installed", get("/updates"))
        self.assertIn("/health", get("/updates"))

    def test_validation_points_to_retired_editions_and_articles(self):
        source = self.repo.article_path("FIELD-000001", "en-US")
        retired = self.repo.article_path("FIELD-000002", "en-US")
        metadata, body = load_article(retired)
        save_article(retired, {**metadata, "status": "retired"}, body, raw_body=True)
        metadata, body = load_article(source)
        save_article(
            source, {**metadata, "related": [retired.parent.name]},
            body + "\n[Former procedure](../FIELD-000002/en-US.md)\n",
            raw_body=True,
        )
        findings = self.repo.validate(only_id=source.parent.name)
        self.assertIn(
            ("Warning", "articles/FIELD-000001/en-US.md",
             "Review the link to a retired edition: ../FIELD-000002/en-US.md"),
            findings,
        )
        self.assertIn(
            ("Warning", "articles/FIELD-000001/en-US.md",
             "Review the related article FIELD-000002. All of its editions are retired."),
            findings,
        )

    def test_registry_preserves_reserved_ids(self):
        self.assertEqual(self.repo.reserve_id(), "FIELD-000005")
        self.assertEqual(Repository(self.root).reserve_id(), "FIELD-000006")

    def test_config_reports_path_and_trailing_comma(self):
        config = self.root / "kbforge.yaml"
        config.write_text('{\n  "languages": ["en-US"],\n}\n', encoding="utf-8")
        with self.assertRaisesRegex(
            ValueError, r"kbforge\.yaml:[23]:\d+: .*Remove the trailing comma"
        ) as result:
            Repository(self.root)
        self.assertIn(str(config.resolve()), str(result.exception))

    def test_validation_identifies_bad_metadata_and_stale_translation(self):
        path = self.repo.article_path("FIELD-000001", "en-US")
        metadata, body = load_article(path)
        save_article(path, {**metadata, "revision": 2}, body)
        messages = [message for _, _, message in self.repo.validate()]
        self.assertTrue(any("outdated" in message for message in messages))
        self.assertTrue(any("nonempty owner" in message for message in messages))
        self.assertTrue(any("missing.png" in message for message in messages))

    def test_invalid_article_paths_and_images_are_rejected(self):
        with self.assertRaises(ValueError):
            self.repo.article_path("../branding", "en-US")
        with self.assertRaises(ValueError):
            self.repo.store_image("FIELD-000001", "image.png", b"invalid")

    def test_blank_collection_and_static_site(self):
        location = self.root.parent / "new"
        initialize_collection(location, "New collection", "SUPPORT", 5, "en-US")
        blank = Repository(location)
        self.assertEqual(list(blank.scan()), [])
        self.assertEqual(blank.validate(), [])
        self.assertEqual(blank.reserve_id(), "SUPPORT-00001")
        with self.assertRaises(FileExistsError):
            initialize_collection(location, "Replacement", "NEW", 5, "en-US")

        destination = self.root.parent / "site"
        self.repo.config["workspace"] = {
            "name": "Support Workspace",
            "logo": "northshore-mark.png",
            "accent": "#1a4c49",
            "navigation": "#193142",
            "background": "#f7f9fa",
        }
        export_html(self.repo, destination, include_pdfs=False)
        index = (destination / "index.html").read_text(encoding="utf-8")
        self.assertIn("<h1>Support Workspace</h1>", index)
        self.assertIn("--workspace-accent:#1a4c49", index)
        self.assertIn("--workspace-navigation:#193142", index)
        self.assertIn("--workspace-background:#f7f9fa", index)
        self.assertIn('<img src="data:image/png;base64,', index)
        self.assertIn('href="articles/FIELD-000001/zh-CN.html"', index)
        self.assertIn('id="reader-search"', index)
        self.assertIn('<option value="categories" selected>Category</option>', index)
        self.assertIn("Confirm the input number", index)
        self.assertNotIn("FIELD-000004", index)
        page = (destination / "articles/FIELD-000001/en-US.html").read_text(
            encoding="utf-8"
        )
        self.assertIn('href="../FIELD-000002/en-US.html"', page)
        self.repo.config["catalog"] = {"default_group": "owner"}
        self.repo.validate_config()
        owner_site = self.root.parent / "owner-site"
        export_html(self.repo, owner_site, include_pdfs=False)
        owner_index = (owner_site / "index.html").read_text(encoding="utf-8")
        self.assertIn('<option value="categories" selected>Category</option>', owner_index)
        self.assertIn('href="../../index.html"', page)
        self.assertIn("Support Workspace", page)
        self.assertIn("Northshore Field Services", page)
        self.assertIn('href="../../style.css"', page)
        self.assertIn("data:image/png;base64,", page)
        self.assertNotIn('href="/article?', page)
        self.assertNotIn("Download PDF", page)
        self.assertFalse(list(destination.rglob("*.pdf")))
        self.assertFalse((destination / "articles/FIELD-000004").exists())
        with self.assertRaises(FileExistsError):
            export_html(self.repo, destination, include_pdfs=False)

    def test_renumber_requires_force_and_preserves_editions(self):
        old, new = "FIELD-000001", "SUPPORT-00001"
        source = self.repo.article_path(old, "en-US")
        pointing = self.repo.article_path("FIELD-000002", "en-US")
        original = source.read_bytes()
        self.assertIn(pointing, renumber(self.repo, old, new))
        self.assertEqual(source.read_bytes(), original)
        self.assertFalse(self.repo.article_path(new, "en-US").exists())

        renumber(self.repo, old, new, force=True)
        self.assertFalse(source.parent.exists())
        for language in ("en-US", "zh-CN"):
            metadata, _ = load_article(self.repo.article_path(new, language))
            self.assertEqual(metadata["id"], new)
            self.assertEqual(metadata["previous_ids"], [old])
        self.assertTrue(
            (self.repo.article_path(new, "en-US").parent / "assets").is_dir()
        )
        metadata, body = load_article(pointing)
        self.assertEqual(metadata["related"], [new])
        self.assertIn(f"../{new}/en-US.md", body)
        with self.assertRaisesRegex(ValueError, "already in use or reserved"):
            renumber(self.repo, new, old, force=True)

    def test_export_markdown_packages_includes_source_and_images(self):
        path = self.root.parent / "markdown.zip"
        cover = self.repo.path("branding", "example-cover.pdf")
        cover.write_bytes(b"%PDF-fake cover")
        article = self.repo.article_path("FIELD-000001", "en-US")
        metadata, body = load_article(article)
        save_article(article, {**metadata, "cover_pdf": cover.name}, body, raw_body=True)
        with patch("kbforge.app.shutil.which", return_value=None), redirect_stdout(StringIO()):
            self.assertEqual(main([str(self.root), "--export-packages", "--output", str(path)]), 0)
        with ZipFile(path) as archive:
            article = "markdown/FIELD-000001"
            self.assertEqual(archive.read(f"{article}/en-US.md"), self.repo.article_path("FIELD-000001", "en-US").read_bytes())
            self.assertEqual(archive.read(f"{article}/assets/input-selector.png"), (EXAMPLE / "articles/FIELD-000001/assets/input-selector.png").read_bytes())
            self.assertIn("markdown/FIELD-000004/en-US.md", archive.namelist())
            self.assertNotIn("kbforge.yaml", archive.namelist())
            self.assertEqual(archive.read("branding/example-cover.pdf"), cover.read_bytes())
            names = set(archive.namelist()) - {"branding/example-cover.pdf"}
            self.assertTrue(all(name.startswith("markdown/") for name in names))
        with self.assertRaises(FileExistsError):
            export_packages(self.repo, path)
        missing = self.root.parent / "missing.zip"
        with self.assertRaisesRegex(ValueError, "No Markdown editions"):
            export_packages(self.repo, missing, article_id="MISSING-00001")
        self.assertFalse(missing.exists())

    @unittest.skipUnless(pdf_available(), "Optional PDF dependencies are missing")
    def test_one_package_can_include_all_edition_pdfs(self):
        output = self.root.parent / "combined.zip"
        with redirect_stdout(StringIO()):
            self.assertEqual(main([
                str(self.root), "--export-package", "FIELD-000001", "--with-pdfs", "--output", str(output)
            ]), 0)
        with ZipFile(output) as archive:
            self.assertIn("markdown/FIELD-000001/en-US.md", archive.namelist())
            self.assertIn("markdown/FIELD-000001/zh-CN.md", archive.namelist())
            self.assertIn("markdown/FIELD-000001/assets/input-selector.png", archive.namelist())
            for language in ("en-US", "zh-CN"):
                self.assertTrue(archive.read(f"pdf/FIELD-000001/{language}.pdf").startswith(b"%PDF"))

    def test_import_article_package_validates_and_preserves_source(self):
        source = self.root.parent / "article-package"
        shutil.copytree(EXAMPLE / "articles/FIELD-000001", source)
        for edition in source.glob("*.md"):
            metadata, body = load_article(edition)
            save_article(edition, {**metadata, "id": "IMPORT-00001"}, body)
        with self.assertRaisesRegex(ValueError, "duplicate"):
            import_package(self.repo, source)
        imported, findings = import_package(self.repo, source, separate=True)
        self.assertEqual(imported, "IMPORT-00001")
        self.assertFalse(any(item[0] == "Error" for item in findings))
        edition = self.repo.article_path(imported, "zh-CN")
        self.assertEqual(edition.read_bytes(), (source / edition.name).read_bytes())
        self.assertTrue((edition.parent / "assets/input-selector.png").exists())
        with self.assertRaisesRegex(ValueError, "already in use or reserved"):
            import_package(self.repo, source)

        before = self.repo.path("registry", "ids.yaml").read_bytes()
        for edition in source.glob("*.md"):
            metadata, body = load_article(edition)
            save_article(edition, {**metadata, "id": "IMPORT-00002"}, body)
        (source / "assets/input-selector.png").unlink()
        with self.assertRaisesRegex(ValueError, "failed validation"):
            import_package(self.repo, source)
        self.assertFalse(self.repo.path("articles", "IMPORT-00002").exists())
        self.assertEqual(self.repo.path("registry", "ids.yaml").read_bytes(), before)

    def test_package_can_fill_a_gap_below_allocation_start(self):
        article_id = "FIELD-000001"
        source = self.root.parent / "recovered"
        shutil.move(self.repo.path("articles", article_id), source)
        registry = self.repo.path("registry", "ids.yaml")
        reservations = json.loads(registry.read_text(encoding="utf-8"))
        del reservations[article_id]
        registry.write_text(json.dumps(reservations), encoding="utf-8")
        self.repo.config["identifiers"]["start"] = 2
        self.assertEqual(import_package(self.repo, source)[0], article_id)
        self.assertTrue(self.repo.article_path(article_id, "en-US").is_file())

    def test_author_migration_previews_and_preserves_existing_content(self):
        first = self.repo.article_path("FIELD-000001", "en-US")
        second = self.repo.article_path("FIELD-000002", "en-US")
        metadata, body = load_article(second)
        save_article(second, {**metadata, "author": "Original Author"}, body)
        existing = second.read_bytes()
        original = first.read_bytes()
        preview = migrate_articles(self.repo, "author", "New Author")
        self.assertIn(first, preview)
        self.assertNotIn(second, preview)
        self.assertEqual(first.read_bytes(), original)

        self.assertEqual(
            migrate_articles(self.repo, "author", "New Author", force=True), preview
        )
        self.assertEqual(second.read_bytes(), existing)
        self.assertEqual(
            first.read_bytes().split(b"---", 2)[2], original.split(b"---", 2)[2]
        )
        self.assertEqual(load_article(first)[0]["author"], "New Author")
        self.assertEqual(migrate_articles(self.repo, "author", "Other", force=True), [])
