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
