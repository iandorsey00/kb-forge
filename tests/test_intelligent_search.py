from functools import partial
from ipaddress import ip_address
import json
import os
from pathlib import Path
from shutil import copytree, which
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch
from urllib.parse import urlencode

from kbforge import app
from kbforge.network import AddressHTTPServer
from kbforge.repository import Repository, load_article, save_article, write_json
from local_knowledge import Engine, chunks, describe
from local_knowledge.cache import fingerprint
from local_knowledge.search import SearchRequest, search
from local_knowledge.summaries import Catalog
from test_network import request, running
from test_pdf_import import PDF_TOOLS, fictional_pdf
from tools.search_cases import fixture

ROOT = Path(__file__).resolve().parents[1]
ENV = dict(KBFORGE_INTELLIGENT_SEARCH="1", KNOWLEDGE_REVIEW_KEY="r" * 40,
           KBFORGE_CHAT_DRAFTS="0", KBFORGE_SEARCH_SEMANTIC="0")


class Embed:
    def __init__(self):
        self.calls = []

    def embedding_identity(self):
        return "test-v1"

    def embed(self, texts):
        self.calls.append(len(texts))
        return [[1, 0] if "latch" in s.casefold() else [0, 1] for s in texts]

    def generate(self, *_):
        raise AssertionError("Search must never call generation")


@unittest.skipUnless(which("pandoc"), "Requires Pandoc")
class SearchTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.repo = Repository(copytree(ROOT / "tests/fixtures/lumen", self.root / "collection"))
        self.cases = fixture(self.repo)
        self.enterContext(patch.dict(os.environ, ENV | {"KBFORGE_SEARCH_COLLECTION": str(self.repo.root)}))
        self.server = AddressHTTPServer(ip_address("127.0.0.1"), 0, partial(app.Handler, self.repo, "search-test"))
        self.enterContext(running(self.server))
        self.addCleanup(self.close_index)
        self.headers = {"Origin": f"http://127.0.0.1:{self.server.server_port}", "X-KB-Search": "1",
                        "Content-Type": "application/x-www-form-urlencoded"}

    def close_index(self):
        if service := getattr(self.server, "intelligent_search_index", None):
            for pool in service.preparation.pools.values():
                pool.shutdown(wait=True, cancel_futures=True)

    def post(self, path, fields, *, code=200, headers=None):
        status, _, body = request(self.server, path, method="POST", headers=self.headers if headers is None else headers,
                                  body=urlencode({"_token": "search-test", **fields}))
        self.assertEqual(status, code, body[:300])
        return json.loads(body) if code == 200 else body

    def query(self, q, **fields):
        return self.post("/search", {"q": q, "mode": "lexical", **fields})

    def prepare(self, *, pdf=False):
        deadline = time.monotonic() + 25
        while time.monotonic() < deadline:
            state = self.query("LAB-0031")["coverage"]
            if not (state["markdown_pending"] or (pdf and state["pdf_pending"])):
                return
            time.sleep(.08)
        self.fail(state)

    def test_fictional_retrieval_and_excerpt_fidelity(self):
        self.prepare()
        for case in self.cases:
            with self.subTest(case=case["name"]):
                result = self.query(case["question"], language=case.get("language", ""))["results"]
                if case.get("empty"):
                    self.assertFalse(result)
                    continue
                record = next(r for r in result[:5] if r["id"] == case["article"])
                self.assertEqual(record["language"], case["language"])
                self.assertEqual(record["revision"], 1)
                self.assertEqual(record["status"], "published")
                if "heading" in case:
                    self.assertTrue(any(p["heading"] == case["heading"] and p["excerpt"] == case["excerpt"]
                                        for p in record["passages"]))

    def test_live_exact_duplicate_table_and_stale_revision(self):
        self.prepare()
        hit = self.query("PulseLatch")["results"][0]
        two = [p for p in hit["passages"] if "PulseLatch" in p["excerpt"]]
        self.assertEqual(len(two), 2)
        loc = two[1]["location"]
        data = self.post("/search/read", {"locations": json.dumps([loc])})
        resolution, = data["positions"]
        self.assertTrue(resolution["exact"])
        position = resolution["position"]
        self.assertIn(f'<li data-kb-search-hit="{position}">Check', data["html"])
        self.assertRegex(data["html"], rf'<ol start="7"[^>]*>\s*<li data-kb-search-hit="{position}">')
        self.assertIn("<strong>Pulse</strong>Latch [1]", data["html"])
        self.assertNotIn('<script>', data["html"])
        table = self.query('"Copper test"')["results"][0]["passages"][0]
        opened = self.post("/search/read", {"locations":json.dumps([table["location"]])})
        self.assertIn(f'<tr data-kb-search-hit="{opened["positions"][0]["position"]}"', opened["html"])
        self.assertIn("Copper test | 8 ms | Only when wet", table["excerpt"])
        path = self.repo.article_path("LAB-0031", "en-US")
        meta, body = load_article(path)
        save_article(path, dict(meta, revision=2), body)
        self.post("/search/read", {"locations": json.dumps([loc])}, code=409)

    def test_scope_tokens_and_filtered_cache_integrity(self):
        self.prepare()
        result = self.query("RV-21S")["results"]
        excluded = next(r for r in result if r["id"] == "LAB-0031")
        self.assertEqual(excluded["applicability"], "exclusion")
        self.post("/search", {"q": "latch"}, code=403, headers=self.headers | {"Origin": "http://127.0.0.1:1"})
        self.post("/search", {"q": "latch", "_token": "bad"}, code=403)
        self.assertEqual(request(self.server, "/search/read")[0], 404)
        with patch.dict(os.environ, KBFORGE_CHAT_DRAFTS="1"):
            self.prepare()
            draft = self.query("pumice", status="draft")["results"][0]
            self.assertEqual(draft["status"], "draft")
        self.post("/search/read", {"locations": json.dumps([draft["article"]])}, code=409)
        with patch.dict(os.environ, KNOWLEDGE_REVIEW_KEY=""):
            self.assertEqual(request(self.server, "/search")[0], 404)

        service = self.server.intelligent_search_index
        editions, _ = service.snapshot(self.repo, False)
        engine = Engine(Embed(), str(self.root / "test.sqlite"))
        partition = fingerprint("search", str(self.repo.root), "")
        unrelated = fingerprint("unrelated")
        engine.cache.refused(partition, unrelated)
        engine.cache.save(partition, {fingerprint("other"): [1, 0]})
        summaries = self.root / "summary.sqlite"
        summary_provider = Embed()
        summary_provider.context = 8192
        summary_provider.generation_identity = lambda: "fictional-summary-model"
        summary_provider.summarize = lambda *_: "Bench reference"
        catalog = Catalog(summaries, "fictional-collection", summary_provider)
        summary_docs = [{k: d[k] for k in ("id", "language", "title", "status", "sections")}
                        for d in editions if d["id"] in ("LAB-0031", "LAB-0032")]
        catalog.control("start", summary_docs)
        catalog.worker.join(5)
        summary_snapshot = catalog.snapshot(summary_docs, "review", "en-US")
        self.assertEqual(len(catalog.lookup(summary_snapshot)[0]), 2)
        summary_bytes = summaries.read_bytes()
        args = dict(engine=engine, collection=str(self.repo.root))
        full = search(SearchRequest("latch"), editions, **args)
        engine.provider.calls.clear()
        search(SearchRequest("latch", language="en-US", product="RV-21"), editions, **args)
        loc = excluded["article"]
        self.post("/search/read", {"locations": json.dumps([loc])})
        again = search(SearchRequest("latch"), editions, **args)
        self.assertEqual(full["total"], again["total"])
        self.assertEqual(engine.provider.calls, [1, 1])
        self.assertEqual(again["timings"]["generation_calls"], 0)
        self.assertTrue(engine.cache.lookup(partition, {fingerprint("other")}))
        from sqlite3 import connect
        from contextlib import closing
        with closing(connect(engine.cache.path)) as db:
            self.assertIsNotNone(db.execute("SELECT attempts FROM retry_v1 WHERE fingerprint=?", (unrelated,)).fetchone())
        self.assertEqual(summaries.read_bytes(), summary_bytes)
        self.assertEqual(len(catalog.lookup(summary_snapshot)[0]), 2)

    def test_legacy_vectors_are_read_only_and_semantic_failure_falls_back(self):
        self.prepare()
        editions, _ = self.server.intelligent_search_index.snapshot(self.repo, False)
        legacy = self.root / "legacy.sqlite"
        previous = Engine(Embed(), str(legacy))
        rows = list(chunks(editions, "review", "en-US"))
        previous.semantic("review", "en-US", rows, list(map(describe, rows)), ("latch",), [], range(len(rows)))
        reference = legacy.read_bytes()
        provider = Embed()
        result = search(SearchRequest("latch", language="en-US"), editions, Engine(provider), legacy_cache=str(legacy))
        self.assertEqual(provider.calls, [1])
        self.assertEqual(legacy.read_bytes(), reference)
        with patch.object(provider, "embed", side_effect=OSError):
            fallback = search(SearchRequest("PulseLatch"), editions, Engine(provider))
        self.assertEqual(fallback["mode"], "fallback")
        self.assertEqual(fallback["results"][0]["edition"]["id"], "LAB-0031")

    @unittest.skipUnless(PDF_TOOLS, "Requires local PDF extraction tools")
    def test_original_pdf_page_is_verified_and_replacement_is_rejected(self):
        cfg = self.repo.config
        cfg["templates"]["guide"]["presentation"] = "original-pdf"
        write_json(self.repo.root / "kbforge.yaml", cfg)
        self.repo = Repository(self.repo.root)
        self.server.RequestHandlerClass = partial(app.Handler, self.repo, "search-test")
        path = self.repo.article_path("LAB-0031", "en-US")
        folder = path.parent / "assets"
        folder.mkdir()
        file = folder / "bench.pdf"
        original = fictional_pdf(text_pages=(("Unrelated folio",), ("Garnet pendulum indicator",)))
        file.write_bytes(original)
        meta, body = load_article(path)
        save_article(path, dict(meta, original_pdf=file.name), body)
        self.prepare(pdf=True)
        hit = self.query("Garnet pendulum")["results"][0]["passages"][0]
        self.assertEqual(hit["page"], 2)
        self.assertIn("Garnet pendulum indicator", hit["excerpt"])
        self.assertTrue(hit["pdf"].endswith("#page=2"))
        url = hit["pdf"].split("#")[0]
        self.assertEqual(request(self.server, url)[2], original)
        file.write_bytes(fictional_pdf(text_pages=(("Replacement page",),)))
        self.assertEqual(request(self.server, url)[0], 409)


class SearchJudgments(unittest.TestCase):
    def test_corrupted_records_fail_mechanical_checks(self):
        from tools.search_trial import assess

        case = dict(article="LAB-0031", language="en-US", revision=1, status="published",
                    applicability="exclusion", heading="Station check", position=7,
                    excerpt="Check the latch only when isolated.")
        part = {k: case[k] for k in ("heading", "position", "excerpt")}
        edition = dict(id=case["article"], language=case["language"], revision=case["revision"],
                       status=case["status"], applicability=case["applicability"], passages=[part])
        allowed = {("LAB-0031", "en-US"): "published"}
        self.assertEqual(assess(case, [edition], allowed, locations=True)["outcome"], "PASS")
        for mutation in (dict(id="LAB-0032"), dict(language="zh-CN"), dict(revision=2),
                         dict(status="draft"), dict(applicability="listed"),
                         dict(passages=[dict(part, heading="Unrelated section")]),
                         dict(passages=[dict(part, position=3)]),
                         dict(passages=[dict(part, excerpt="Check the latch.")])):
            with self.subTest(mutation=mutation):
                self.assertEqual(assess(case, [edition | mutation], allowed, locations=True)["outcome"], "FAIL")
        pdf = dict(case, page=7)
        del pdf["position"]
        edition["passages"] = [dict(part, position=-7)]
        self.assertEqual(assess(pdf, [edition], allowed, locations=True)["outcome"], "PASS")
        edition["passages"][0]["position"] = -8
        self.assertEqual(assess(pdf, [edition], allowed, locations=True)["outcome"], "FAIL")
