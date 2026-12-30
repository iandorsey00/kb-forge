"""Interruptible private pilot reports, with no model or production dependency."""
from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from local_knowledge import Engine
from test_chat_synthesis import Writer
from tools import kbforge_pilot as pilot
from tools.manual_cases import manuals, questions


class PilotTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.requests = []
        self.engine = Engine(Writer())

    def cli(self, *args):
        with redirect_stdout(StringIO()) as out:
            code = pilot.main([*args, "--json", "--root", str(self.root)])
        return code, json.loads(out.getvalue())

    def send(self, question):
        self.requests.append(question)
        result = self.engine.ask("review", manuals(), "en-US", question, diagnostics=True)
        result["retrieval"]["generation_model"] = "synthetic:test"
        return result

    def test_interrupt_resume_atomic_json_and_compare(self):
        def interrupt(q):
            if len(self.requests) == 2:
                raise OSError("private folder and token")
            return self.send(q)
        with patch.object(pilot, "operation", return_value=interrupt):
            code, interrupted = self.cli("start", "--ollama")
        self.assertEqual(code, 2)
        self.assertEqual(interrupted["outcomes"], {"PASS": 2, "ERROR": 1, "SKIPPED": 5})
        rid = interrupted["id"]
        self.assertEqual(self.cli("status", "--id", rid)[1]["stage"], "interrupted")
        with patch.object(pilot, "operation", return_value=self.send):
            code, report = self.cli("resume", "--id", rid)
        self.assertEqual(code, 0, report)
        self.assertEqual(report["outcomes"], {"PASS": 8})
        self.assertEqual(report["latency_ms"]["p95"], report["latency_ms"]["maximum"])
        self.assertEqual(self.requests, list(questions().values()))
        self.assertEqual(self.cli("status", "--id", rid)[1]["completed"], 8)
        self.assertNotRegex(json.dumps(report), "Oriole|CastLeaf|token|question|private folder")
        code, private = self.cli("results", "--private", "--id", rid, "--compare", str(self.root / rid))
        self.assertEqual(code, 0)
        self.assertFalse(private["results"][1]["answer_changed"])
        self.assertIn("CastLeaf", str(private))
        self.assertFalse(list(self.root.rglob("*.tmp")))

    def test_exclusive_and_no_automatic_private_pass(self):
        with pilot.exclusive(self.root):
            self.assertEqual(self.cli("start", "--workspace", "18775"), (2, {"error":"busy"}))
        with patch.object(pilot, "operation", return_value=self.send):
            code, report = self.cli("start", "--workspace", "18775", "--case", "M01", "--brand", "Fictional")
        self.assertEqual(code, 3)
        self.assertIn("Fictional", self.requests[0])
        self.assertNotIn("Fictional", str(report))
        self.assertEqual(report["outcomes"], {"REVIEW":1})
        with patch.object(pilot, "revision", return_value="changed"):
            self.assertEqual(self.cli("resume", "--id", report["id"])[0], 2)

    def test_unknown_failed_and_missing_call_are_distinct(self):
        result = self.send(questions()["T04"])
        result["retrieval"]["generation_completed"] = False
        self.assertEqual(pilot.assess("T04", result, None)[0], "FAIL")
        result.update(answer="I cannot confirm this.", sources=[])
        self.assertEqual(pilot.assess("T04", result, 18775)[0], "ABSTAIN")
        result["answer"] = ""
        self.assertEqual(pilot.assess("T04", result, 18775)[0], "ERROR")
