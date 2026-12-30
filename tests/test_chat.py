"""Exercise both HTTP boundaries against the bilingual readiness collection."""
from functools import partial
from http.server import ThreadingHTTPServer
from ipaddress import ip_address
import json
import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from urllib.parse import urlencode

from kbforge import app, chat_feed
from kbforge.network import AddressHTTPServer, Deployment
from kbforge.publishing import export_html
from kbforge.reader import PublishedSite, ReaderServer
from kbforge.repository import Repository, load_article, save_article
from local_knowledge import Engine
from local_knowledge.__main__ import Handler, Ollama
from test_network import running, request
from test_pdf_import import fictional_pdf, PDF_TOOLS, OCR_TOOLS

LOCAL = ip_address("127.0.0.1")
FIXTURE = Path(__file__).parent / "fixtures" / "lumen"


class Model:
    answer = "Check the procedure [1]."

    def embed(self, texts):
        return [[1, 0] if "kit" in t else [0, 1] for t in texts]

    def generate(self, data):
        self.prompt = data
        return self.answer


class ChatTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.repo = Repository(shutil.copytree(FIXTURE, self.root / "collection"))
        self.model = Model()
        self.engine = Engine(self.model)

    def start(self):
        api = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        api.keys = {"published": "p"*40, "review": "r"*40}
        api.engine = self.engine
        self.api = self.enterContext(running(api))
        self.enterContext(patch.dict(os.environ, KNOWLEDGE_PORT=str(api.server_port),
                                    KNOWLEDGE_REVIEW_KEY=api.keys["review"],
                                    KNOWLEDGE_PUBLISHED_KEY=api.keys["published"],
                                    KBFORGE_CHAT_COLLECTION=str(self.repo.root),
                                    KBFORGE_CHAT_DRAFTS="1"))

    def query(self, server, **updates):
        form = dict(question="kit", mode="chat", history='["service"]', language="en-US", _token="test")
        form.update(updates)
        headers = {"Content-Type": "application/x-www-form-urlencoded",
                   "Origin": f"http://127.0.0.1:{server.server_port}", "X-KB-Chat": "1"}
        return request(server, "/chat", method="POST", headers=headers, body=urlencode(form))

    def test_workspace_authorization_and_refresh(self):
        self.start()
        server = AddressHTTPServer(LOCAL, 0, partial(app.Handler, self.repo, "test"))
        with running(server):
            self.assertEqual(self.query(server, _token="bad")[0], 403)
            self.assertIn(b"Includes unapproved drafts", request(server, "/chat")[2])
            article = request(server, "/article?id=LAMP-0003&language=en-US")
            self.assertIn(b'id="kb-intro"', article[2])
            status, headers, data = self.query(server)
            self.assertEqual(status, 200)
            self.assertEqual(headers["Cache-Control"], "no-store")
            source = json.loads(data)["sources"][0]
            self.assertEqual(source["status"], "draft")
            self.assertTrue(source["url"].endswith("#kb-intro"))
            self.assertEqual(self.model.prompt["previous_questions"], ["service"])
            self.assertNotIn(b"LAMP-0004", data)
            os.environ["KBFORGE_CHAT_DRAFTS"] = "0"
            self.assertNotIn(b"LAMP-0003", self.query(server)[2])
            os.environ["KBFORGE_CHAT_DRAFTS"] = "1"
            path = self.repo.article_path("LAMP-0003", "en-US")
            meta, body = load_article(path)
            save_article(path, dict(meta, status="retired"), body)
            self.assertNotIn(b"LAMP-0003", self.query(server)[2])
            del os.environ["KBFORGE_CHAT_COLLECTION"]
            self.assertEqual(self.query(server)[0], 404)

    def test_reader_cannot_select_review_or_use_history_cache(self):
        self.start()
        docs = list(chat_feed.review(self.repo, "en-US", True, []))
        self.engine.ask("review", docs, "en-US", "kit")
        payload = json.dumps(dict(documents=docs, question="kit", language="en-US", scope="review"))
        self.assertEqual(request(self.api, "/v1/chat", method="POST", body=payload)[0], 403)
        auth = {"Authorization": "Bearer " + self.api.keys["published"]}
        response = request(self.api, "/v1/search", method="POST", body=payload, headers=auth)
        self.assertEqual(response[0], 200)
        self.assertNotIn(b"LAMP-0003", response[2])
        site = self.root / "published"
        export_html(self.repo, site, include_api=True, include_pdfs=False)
        settings = Deployment("server", LOCAL, 0, "127.0.0.1", None, False)
        with running(ReaderServer(settings, PublishedSite(site))) as reader:
            self.assertEqual(request(reader, "/chat", method="POST")[0], 403)
            self.assertNotIn(b"draft", request(reader, "/chat")[2])
            self.assertIn(b'href="/chat"', request(reader)[2])
            self.assertNotIn(b'href="/chat"', (site / "index.html").read_bytes())
            status, headers, data = self.query(reader, scope="review", drafts="1", question="adapter")
            self.assertEqual(status, 200)
            self.assertIn(b"LAMP-0002", data)
            self.assertNotIn(b"LAMP-0003", data)
            self.assertNotIn(b"zh-CN", data)
            del os.environ["KNOWLEDGE_PUBLISHED_KEY"]
            self.assertEqual(request(reader, "/chat")[0], 404)

    def test_forbidden_post_returns_denial_without_processing_body(self):
        self.start()
        # Multiple TCP buffers of invalid JSON. Never deserialize or invoke
        # the engine, even for a credential accompanied by a browser Origin.
        body = b"untrusted" * 32768
        with patch.object(self.engine, "ask") as ask:
            for headers in ({}, {"Origin": "http://127.0.0.1",
                                  "Authorization": "Bearer " + self.api.keys["review"]}):
                status, _, reply = request(self.api, "/v1/chat", method="POST", headers=headers, body=body)
                self.assertEqual((status, reply), (403, b"{}"))
            ask.assert_not_called()

    def test_draft_retired_while_generating(self):
        self.start()
        server = AddressHTTPServer(LOCAL, 0, partial(app.Handler, self.repo, "test"))

        def retire(data):
            path = self.repo.article_path("LAMP-0003", "en-US")
            meta, body = load_article(path)
            save_article(path, dict(meta, status="retired"), body)
            return "Draft kit instructions [1]"

        self.model.generate = retire
        with running(server):
            status, _, data = self.query(server)
            self.assertEqual(status, 503)
            self.assertNotIn(b"kit", data)

    def test_local_model_guard(self):
        provider = Ollama()
        for info in ({"remote_host": "example.invalid"}, {"remote_model": "hosted"}):
            with patch.object(provider, "call", return_value=info) as call:
                with self.assertRaises(ValueError):
                    provider.embed(["private"])
                call.assert_called_once_with("show", model=provider.embedding)

    def test_degraded_and_invalid_citations(self):
        docs = list(chat_feed.review(self.repo, "en-US", False, []))
        self.model.answer = "Try [88]"
        self.assertFalse(self.engine.ask("published", docs, "en-US", "adapter")["answer"])
        result = Engine(None).ask("published", docs, "en-US", "disconnect adapter inspection")
        self.assertEqual(result["sources"][0]["id"], "LAMP-0002")
        self.assertEqual(len(result["warnings"]), 2)
        self.assertFalse(Engine(None).ask("review", docs, "zh-CN", "adapter")["sources"])

    @unittest.skipUnless(PDF_TOOLS and OCR_TOOLS, "Requires local PDF and OCR tools")
    def test_original_pages(self):
        path = self.repo.article_path("LAMP-0003", "en-US")
        meta, body = load_article(path)
        self.repo.templates["manual"] = {"presentation": "original-pdf"}
        save_article(path, dict(meta, type="manual", original_pdf="manual.pdf"), body)
        (path.parent / "assets").mkdir(exist_ok=True)
        (path.parent / "assets/manual.pdf").write_bytes(fictional_pdf(scanned=True))
        with patch.dict(os.environ, KBFORGE_CHAT_OCR="eng"):
            docs = list(chat_feed.review(self.repo, "en-US", True, []))
        pages = docs[-1]["sections"]
        self.assertIn("relay", pages[-2]["text"])
        self.assertIn("OCR", pages[-1]["heading"])
        self.assertTrue(pages[-1]["url"].endswith("#page=2"))

    @unittest.skipUnless(os.getenv("KB_REAL_MODELS") == "1", "Opt-in Ollama acceptance")
    def test_real_models(self):
        provider = Ollama()
        self.assertEqual(len(provider.embed(["lamp"])[0]), 1024)
        docs = list(chat_feed.review(self.repo, "en-US", False, []))
        result = Engine(provider).ask("review", docs, "en-US", "What input voltage does Lumen 7 require?")
        self.assertFalse(result["warnings"])
        self.assertRegex(result["answer"], r"12\s*[Vv]")
        self.assertTrue(any("12 V" in source["excerpt"] for source in result["sources"]))
