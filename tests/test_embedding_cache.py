"""Cache lifecycle tests use a new service engine for every simulated restart."""
from pathlib import Path
import sqlite3
from contextlib import closing
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from local_knowledge import Engine
from local_knowledge.__main__ import Ollama


def edition(name, status="published"):
    return dict(id=name, title=name, status=status, language="en-US", revision=1,
                sections=[dict(heading="Setup", text="Fictional passage " + name, url="/lamp")])


class CountingModel:
    digest = "version-one"

    def __init__(self):
        self.passages = []

    def embedding_identity(self):
        return self.digest

    def embed(self, texts):
        self.passages.extend(t for t in texts if t != "question")
        return [[1, 0] for _ in texts]


class CacheTest(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(TemporaryDirectory())) / "vectors.sqlite3"
        self.model = CountingModel()
        self.docs = [edition("Lamp"), edition("Switch", "draft")]

    def search(self, scope="review", language="en-US"):
        self.model.passages.clear()
        result = Engine(self.model, self.path).ask(scope, self.docs, language, "question", search=True)
        self.assertEqual(result["warnings"], [])
        return result["sources"]

    def count(self):
        with closing(sqlite3.connect(self.path)) as db:
            return db.execute("SELECT COUNT(*) FROM passage_v1").fetchone()[0]

    def test_restart_change_and_retag(self):
        self.search()
        self.assertEqual(len(self.model.passages), 2)
        self.docs[0]["revision"] += 1
        self.assertEqual(self.search()[0]["revision"], 2)
        self.assertFalse(self.model.passages)
        self.docs[0]["sections"][0]["text"] = "Updated procedure"
        self.assertEqual(self.search()[0]["excerpt"], "Updated procedure")
        self.assertEqual(len(self.model.passages), 1)
        self.model.digest = "version-two"
        self.search()
        self.assertEqual(len(self.model.passages), 2)
        self.assertEqual(self.count(), 2)
        for private in (b"Updated procedure", b"Switch", b"question"):
            self.assertNotIn(private, self.path.read_bytes())

    def test_isolation_promotion_withdrawal_and_empty_snapshot(self):
        self.search()
        self.assertEqual(len(self.search("published")), 1)
        self.assertEqual(len(self.model.passages), 1)
        self.assertEqual(self.count(), 3)
        self.assertFalse(self.search(language="zh-CN"))
        self.assertEqual(self.count(), 3)
        self.docs[1]["status"] = "published"
        self.assertEqual(self.search()[1]["status"], "published")
        self.assertEqual(len(self.model.passages), 1)
        self.docs[0]["status"] = "withdrawn"
        self.docs[1]["status"] = "draft"
        self.assertFalse(self.search("published"))
        self.assertEqual(self.count(), 2)
        self.assertEqual([s["id"] for s in self.search()], ["Switch"])
        self.assertEqual(self.count(), 1)
        self.docs.clear()
        self.assertFalse(self.search())
        self.assertEqual(self.count(), 0)

    def test_incomplete_model_batch_is_never_saved(self):
        with patch.object(self.model, "embed", return_value=[[1, 0]]):
            result = Engine(self.model, self.path).ask("review", self.docs, "en-US", "Lamp", search=True)
        self.assertTrue(result["warnings"])
        self.assertEqual(self.count(), 0)
        self.search()
        self.assertEqual(len(self.model.passages), 2)

    def test_ollama_digest_changes_under_same_tag(self):
        provider = Ollama()
        provider.embedding = "fixture"
        tags = {"models": [{"name": "fixture:latest", "digest": "v1"}]}
        with patch.object(provider, "call", return_value=tags):
            original = provider.embedding_identity()
            tags["models"][0]["digest"] = "v2"
            self.assertNotEqual(original, provider.embedding_identity())
            tags["models"].clear()
            with self.assertRaises(ValueError):
                provider.embedding_identity()


class CacheRecoveryTest(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(TemporaryDirectory())) / "index.db"
        self.docs = [edition(str(i)) for i in range(2224)]
        self.model = CountingModel()

    def stats(self, question="question", scope="review", language="en-US"):
        return Engine(self.model, self.path).ask(scope, self.docs, language, question,
                                                 search=True, diagnostics=True)["retrieval"]

    def test_batch_failure_does_not_strand_tail_or_invalidate_hits(self):
        all_docs = self.docs
        self.docs = all_docs[:1060]
        self.assertEqual(self.stats()["vectors_saved"], 1060)
        self.docs = all_docs
        self.docs[1684] = edition("BadInput")
        original = self.model.embed

        def failing(texts):
            if any("BadInput" in s for s in texts):
                raise ValueError("private content")
            return original(texts)

        with patch.object(self.model, "embed", side_effect=failing):
            first = self.stats()
            self.assertEqual((first["cache_hits"], first["cache_misses"]), (1060, 1164))
            self.assertEqual(first["vectors_saved"], 1163)
            self.assertEqual(first["vectors_unresolved"], 1)
            self.assertEqual(first["fallback"], "partial")
            self.assertNotIn("private", str(first))
            warm = self.stats("other")
            self.assertEqual((warm["vectors_loaded"], warm["passage_calls"]), (2223, 1))
            self.assertEqual(warm["batch_failures"], {"input_rejected": 1})
        self.assertEqual(self.stats()["vectors_saved"], 1)
        warm = self.stats("new question")
        self.assertEqual((warm["cache_hits"], warm["cache_misses"], warm["query_calls"],
                          warm["passage_calls"]), (2224, 0, 1, 0))
        self.assertIsNone(warm["fallback"])

    def test_duplicate_keys_invalidation_and_partitions(self):
        self.docs = [edition("One"), edition("Two"), edition("Two"), dict(edition("Two"), language="zh-CN")]
        self.assertEqual(self.stats()["distinct_keys"], 2)
        self.assertEqual(self.stats(language="zh-CN")["cache_misses"], 1)
        self.assertEqual(self.stats(scope="published")["cache_misses"], 2)
        self.assertEqual(self.stats()["passage_calls"], 0)
        self.docs[0]["sections"][0]["text"] += " Revision."
        self.assertEqual(self.stats()["vectors_saved"], 1)
        self.docs[0]["status"] = "retired"
        self.assertEqual(self.stats()["invalidation"], {"snapshot_change": 1})
        self.model.digest = "different-model"
        self.assertEqual(self.stats()["invalidation"], {"model_change": 1})
        self.docs.clear()
        self.assertEqual(self.stats()["invalidation"], {"empty_snapshot": 1})

    def test_bad_norm_and_dimension_repaired(self):
        self.docs = self.docs[:2]
        self.stats()
        for size, reason in ((1, "encoding"), (4, "cached_dimension"), (8, "cached_norm")):
            with closing(sqlite3.connect(self.path)) as db, db:
                db.execute("UPDATE passage_v1 SET vector=?", (bytes(size),))
            data = self.stats()
            self.assertEqual(data["invalid_vectors"], {reason: 2})
            self.assertEqual(data["vectors_saved"], 2)
            self.assertEqual(self.stats()["cache_misses"], 0)

    def test_cooperative_cancel_keeps_completed_batch(self):
        from local_knowledge.diagnostics import Cancelled
        engine = Engine(self.model, self.path)
        with self.assertRaises(Cancelled):
            engine.ask("review", self.docs, "en-US", "question",
                       cancelled=lambda: len(self.model.passages) >= 24)
        self.assertEqual(len(self.model.passages), 24)
        self.assertEqual(self.stats()["cache_hits"], 24)

    def test_across_fresh_python_processes(self):
        import subprocess
        import sys
        script = """
import sys
sys.path.insert(0, "tests")
from test_embedding_cache import CountingModel, Engine, edition
engine = Engine(CountingModel(), sys.argv[1])
stats = engine.ask('review', [edition('Sun')], 'en-US', sys.argv[2],
                   search=True, diagnostics=True)['retrieval']
print(stats['vectors_loaded'], stats['passage_calls'], stats['query_calls'])
"""
        def process(question):
            return subprocess.check_output(
                [sys.executable, "-c", script, str(self.path), question],
                cwd=Path(__file__).resolve().parents[1], text=True, timeout=30).strip()
        self.assertEqual(process("sun"), "0 1 1")
        self.assertEqual(process("lamp"), "1 0 1")

    def test_backoff_survives_restart_and_preserves_freshness(self):
        self.docs = [edition("BadInput")]
        original = self.model.embed
        def reject(texts):
            if any("BadInput" in t for t in texts):
                raise ValueError("bad input")
            return original(texts)

        with patch("local_knowledge.cache.time", return_value=1000), patch.object(self.model, "embed", side_effect=reject):
            for _ in range(3):
                self.assertEqual(self.stats()["passage_calls"], 1)
            for _ in range(2):
                data = self.stats()
                self.assertEqual((data["deferred_vectors"], data["passage_calls"], data["vectors_unresolved"]), (1, 0, 1))
                self.assertEqual(data["fallback"], "lexical")
            self.assertEqual(self.stats(scope="published")["passage_calls"], 1)
            with patch("local_knowledge.cache.time", return_value=1061):
                self.assertEqual(self.stats()["passage_calls"], 1)
            self.docs[0]["sections"][0]["text"] += " changed"
            self.assertEqual(self.stats()["passage_calls"], 1)
            self.model.digest = "new"
            self.assertEqual(self.stats()["passage_calls"], 1)
        self.docs.clear()
        self.stats()
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM retry_v1").fetchone()[0], 1)  # Published only.
        self.assertNotIn(b"BadInput", self.path.read_bytes())

    def test_transient_embedding_timeout_is_not_a_negative_cache_entry(self):
        self.docs = self.docs[:1]
        original = self.model.embed
        def transient(texts):
            if texts == ["question"]:
                return original(texts)
            raise TimeoutError()
        with patch.object(self.model, "embed", side_effect=transient):
            for _ in range(4):
                self.assertEqual(self.stats()["batch_failures"], {"timeout": 1})
        self.assertEqual(self.stats()["vectors_saved"], 1)

    def test_packed_norm_memo_does_not_hide_corruption_or_change_scope(self):
        docs = [edition("Tern X1"), edition("Tern X2")]
        engine = Engine(self.model, self.path)
        def ask(q):
            return engine.ask("review", docs, "en-US", q, search=True, diagnostics=True)["retrieval"]
        self.assertEqual(ask("Tern X1")["vectors_saved"], 2)
        self.assertEqual(ask("Tern X1")["scored_vectors"], 1)
        data = ask("Tern X2")
        self.assertEqual((data["reused_norm_checks"], data["passage_calls"]), (2, 0))
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE passage_v1 SET vector=?", (bytes(8),))
        repaired = ask("Tern X2")
        self.assertEqual(repaired["invalid_vectors"], {"cached_norm": 2})
        self.assertEqual(repaired["reused_norm_checks"], 0)
        self.assertEqual(repaired["vectors_saved"], 2)
        docs.clear()
        self.assertEqual(ask("Tern X2")["passages"], 0)
        self.assertEqual(engine._validated, {})
