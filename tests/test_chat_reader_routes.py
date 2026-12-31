"""Only the loopback review article can launch the versioned reader form."""
from functools import partial
from ipaddress import ip_address
import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from urllib.parse import urlencode

from kbforge import app
from kbforge.network import AddressHTTPServer, Deployment
from kbforge.publishing import export_html
from kbforge.reader import PublishedSite, ReaderServer
from kbforge.repository import Repository
from test_network import request, running


class ReaderRoutesTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        fixture = Path(__file__).parent / "fixtures" / "lumen"
        self.repo = Repository(shutil.copytree(fixture, self.root / "lamp"))
        self.local = ip_address("127.0.0.1")
        self.server = self.enterContext(running(AddressHTTPServer(
            self.local, 0, partial(app.Handler, self.repo, "fixture"))))
        self.enterContext(patch.dict(os.environ, KBFORGE_CHAT_COLLECTION=str(self.repo.root),
                                     KNOWLEDGE_REVIEW_KEY="r"*40, KNOWLEDGE_PUBLISHED_KEY="p"*40,
                                     KBFORGE_EVALUATION_KEY="e"*40, KBFORGE_CHAT_READER="1",
                                     KBFORGE_CHAT_DRAFTS="0"))
        self.form = dict(_token="fixture", mode="assist", version="1", locator="b"*64,
                         language="en-US", question="Adapter?", history="[]")

    def headers(self, server):
        return {"Origin": f"http://127.0.0.1:{server.server_port}", "X-KB-Chat": "1",
                "Content-Type": "application/x-www-form-urlencoded"}

    def test_article_only_and_assets_disabled_by_default(self):
        article = "/article?id=LAMP-0001&language=en-US"
        body = request(self.server, article)[2]
        self.assertIn(b'data-locator="', body)
        self.assertNotIn(os.environ["KNOWLEDGE_REVIEW_KEY"].encode(), body)
        self.assertNotIn(os.environ["KBFORGE_EVALUATION_KEY"].encode(), body)
        self.assertNotIn(b"data-locator", request(self.server, article.replace("0001", "0003"))[2])
        self.assertNotIn(b"data-locator", request(self.server, article.replace("0001", "0004"))[2])
        for asset in ("/chat/reader.css", "/chat/reader.js"):
            self.assertEqual(request(self.server, asset)[0], 200)
        del os.environ["KBFORGE_CHAT_READER"]
        self.assertNotIn(b"data-locator", request(self.server, article)[2])
        for asset in ("/chat/reader.css", "/chat/reader.js"):
            self.assertEqual(request(self.server, asset)[0], 404)
        self.assertEqual(request(self.server, "/chat/reader", method="POST",
                                 headers=self.headers(self.server), body=urlencode(self.form))[0], 403)
        self.assertEqual(request(self.server, "/chat")[0], 200)

    def test_no_ambiguous_submission_or_fallback(self):
        headers = self.headers(self.server)
        body = urlencode(self.form)
        with patch("kbforge.chat_reader.request") as read, patch("kbforge.chat.query") as ordinary:
            for name in ("Origin", "X-KB-Chat"):
                incomplete = {k: v for k, v in headers.items() if k != name}
                self.assertEqual(request(self.server, "/chat/reader", method="POST",
                                         headers=incomplete, body=body)[0], 403)
            invalid = [
                ("/chat/reader", dict(headers, Origin="https://example.invalid"), body),
                ("/chat/reader", headers, body.replace("_token=fixture", "_token=invalid")),
                ("/chat/reader", headers, body + "&locator=second"),
                ("/chat/reader?mode=chat", headers, body),
                ("/chat", headers, body.replace("assist", "chat")),
                ("/chat", headers, body + "&mode=chat"),
            ]
            for path, sent, payload in invalid:
                with self.subTest(path=path):
                    self.assertIn(request(self.server, path, method="POST", headers=sent, body=payload)[0],
                                  (400, 403))
            read.assert_not_called()
            ordinary.assert_not_called()

    def test_public_read_only_and_chat_rejects_pins(self):
        site = self.root / "site"
        export_html(self.repo, site, include_api=True, include_pdfs=False)
        settings = Deployment("server", self.local, 0, "127.0.0.1", None, False)
        with running(ReaderServer(settings, PublishedSite(site))) as public:
            article = request(public, "/articles/LAMP-0001/en-US.html")
            self.assertEqual(article[0], 200)
            for token in (b"data-locator", b"ask-article", b"/chat/reader"):
                self.assertNotIn(token, article[2])
            self.assertEqual(request(public, "/chat/reader.js")[0], 404)
            self.assertEqual(request(public, "/chat/reader", method="POST", headers=self.headers(public),
                                     body=urlencode(self.form))[0], 405)
            with patch("kbforge.chat.query") as ordinary:
                payload = urlencode(dict(self.form, mode="chat"))
                self.assertEqual(request(public, "/chat", method="POST", headers=self.headers(public),
                                         body=payload)[0], 400)
                ordinary.assert_not_called()
