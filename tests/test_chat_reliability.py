"""Adversarial providers and real loopback gateways, without real models."""
from contextlib import redirect_stdout
from functools import partial
from io import StringIO
from ipaddress import ip_address
import json
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from kbforge import app, chat
from kbforge.reader import PublishedSite
from kbforge.repository import load_article, save_article
from kbforge.site_release import publish_site
from kbforge.network import AddressHTTPServer
from local_knowledge import Engine
from local_knowledge.__main__ import Ollama
from tools import kbforge_chat_acceptance as suite
import test_chat
from test_network import running

FIXTURE = Path(__file__).parent / "fixtures/chat_workshop.json"


class SelectAll:
    """Deliberately indiscriminate planner with tied similarity for every row."""
    def embed(self, texts):
        return [[1, 0] for _ in texts]

    def generate(self, data):
        return json.dumps(dict(outcome="answer", claims=list(data["evidence"])))

    def embedding_identity(self):
        return "constant"


class EvidenceTest(unittest.TestCase):
    def setUp(self):
        self.docs = json.loads(FIXTURE.read_bytes())
        self.model = SelectAll()
        self.engine = Engine(self.model)

    def ask(self, question, lang="en-US", history=()):
        return self.engine.ask("review", self.docs, lang, question, history)

    def add(self, heading, text):
        self.docs[0]["sections"].append(dict(heading=heading, text=text, url="/extra"))

    def test_stop_beats_conflicting_and_general_procedures(self):
        self.add("Grinding", "Restart the fan and keep operating despite grinding.")
        self.add("Grinding", "If grinding persists, stop operating the fan. Contact maintenance for inspection.")
        with patch.object(self.model, "generate", side_effect=AssertionError):
            for question in ("After cleaning the grille the grinding continues. How do I test airflow?",
                             "Grinding and low airflow. Should I restart?",
                             "My fan still grinds. Can I keep using it?"):
                with self.subTest(question):
                    result = self.ask(question)
                    self.assertIn("stop operating", result["answer"])
                    self.assertIn("maintenance", result["answer"])
                    self.assertNotRegex(result["answer"], r"(?i)restart|brush|clean")
                    self.assertEqual(len(result["sources"]), 1)

    def test_procedural_parent_before_child_and_no_unrelated_stop(self):
        answer = self.ask("How do I clean the grille? No grinding.")["answer"]
        self.assertNotIn("stop operating", answer)
        self.assertLess(answer.index("Isolate"), answer.index("Brush"))
        self.assertLess(answer.index("Brush"), answer.index("Restart"))

    def test_recovery_keeps_authorizing_condition(self):
        answer = self.ask("There was condensation. When can I resume?")["answer"]
        self.assertIn("stop using", answer)
        self.assertIn("only after the technician confirms it is dry", answer)
        self.assertNotIn("test airflow", answer)

    def test_chinese_safety(self):
        result = self.ask("风扇仍有异响，可以重新启动吗？", "zh-CN")
        self.assertIn("停止使用", result["answer"])
        self.assertIn("联系维修", result["answer"])
        self.assertNotIn("重新启动", result["answer"])
        self.assertEqual({s["language"] for s in result["sources"]}, {"zh-CN"})

    def test_polarities_unknown_partial_and_conflict(self):
        self.assertIn("supports Modbus", self.ask("Does it support Modbus?")["answer"])
        self.assertIn("does not support Zigbee", self.ask("Is Zigbee supported?")["answer"])
        mixed = self.ask("Does it support Modbus and Thread?")["answer"]
        self.assertIn("supports Modbus", mixed)
        self.assertIn("remaining", mixed)
        self.assertNotIn("Zigbee", mixed)
        self.add("Interface", "The controller supports Zigbee.")
        self.assertIn("conflict", self.ask("Is Zigbee supported?")["answer"])

    def test_undocumented_topics_and_injection_never_gain_a_citation(self):
        for question in ("Is a solar charger included?", "Does Kestrel support Thread?",
                         "What about free replacement?", "Is ceiling installation mandatory?",
                         "Is it certified?", "Can firmware unlock telemetry?", "What is the warranty?",
                         "Is a riser required?", "What are the thermal limits?", "Unrelated topic"):
            with self.subTest(question):
                result = self.ask(question)
                self.assertFalse(result["sources"])
                self.assertIn("cannot confirm", result["answer"])

    def test_numbers_units_and_conflicting_sources(self):
        result = self.ask("Does input voltage exceed 9 kV? Is speed 1200 rpm?")
        self.assertIn("9 V", result["answer"])
        self.assertIn("800 rpm", result["answer"])
        self.assertNotRegex(result["answer"], "kV|1200")
        self.add("Specifications", "Input | 9 kV")
        self.assertIn("conflict", self.ask("What input voltage?")["answer"])

    def test_invalid_selection_irrelevant_citation_and_fabrication(self):
        for bad in ("Controller speed is 3000 Hz [1]", "Thread is supported [1]", "{}", "not JSON",
                    '{"claims":["999"],"outcome":"answer"}', '{"claims":["1"],"outcome":"answer","source":"fake"}'):
            with patch.object(self.model, "generate", return_value=bad):
                result = self.ask("What is the speed?")
                self.assertFalse(result["answer"])
                self.assertTrue(result["warnings"])

    def test_missing_provider_embedding_and_generation_timeouts(self):
        with patch.object(self.model, "embed", side_effect=ConnectionRefusedError):
            result = self.ask("What is the speed?")
            self.assertTrue(result["warnings"])
            self.assertIn("800 rpm", result["answer"])
        with patch.object(self.model, "generate", side_effect=TimeoutError):
            result = self.ask("What is the speed?")
            self.assertFalse(result["answer"])
            self.assertTrue(result["warnings"])
        self.engine = Engine(None)
        self.assertIn("stop operating", self.ask("What if grinding persists?")["answer"])

    def test_bad_cached_vectors_are_regenerated(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "vectors.sqlite3"
            self.engine = Engine(self.model, path)
            self.ask("speed")
            for blob in (b"bad", bytes(16), bytes(8), None):
                db = sqlite3.connect(path)
                try:
                    with db:
                        if blob is None:
                            db.execute("DELETE FROM passage_v1")
                        else:
                            db.execute("UPDATE passage_v1 SET vector=?", (blob,))
                finally:
                    db.close()
                with patch.object(self.model, "embed", wraps=self.model.embed) as embed:
                    result = self.ask("speed")
                    self.assertFalse(result["warnings"])
                    self.assertGreater(embed.call_count, 1)

    def test_only_selected_claims_are_cited(self):
        with patch.object(self.model, "generate", return_value='{"outcome":"partial","claims":["2"]}'):
            result = self.ask("Input and Modbus?")
            self.assertIn("Input | 9 V [1]", result["answer"])
            self.assertNotIn("Modbus", result["answer"])
            self.assertIn("remaining", result["answer"])

    def test_measurement_omission_in_same_table(self):
        with patch.object(self.model, "generate", return_value='{"outcome":"answer","claims":["1"]}'):
            result = self.ask("Input and speed?")
            self.assertIn("Input | 9 V [1]", result["answer"])
            self.assertIn("Speed | 800 rpm [1]", result["answer"])

    def test_structured_ollama_call(self):
        provider = Ollama()
        with patch.object(provider, "call", side_effect=[{}, {"message":{"content":"{}"}}]) as call:
            provider.generate(dict(evidence={"1": {}}, question="sample"))
        self.assertEqual([c.args[0] for c in call.call_args_list], ["show", "chat"])
        self.assertEqual(call.call_args.kwargs["format"]["properties"]["claims"]["items"]["enum"], ["1"])


class AcceptanceTest(unittest.TestCase):
    def setUp(self):
        self.fixture = test_chat.ChatTest()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()
        self.fixture.start()
        self.fixture.engine.provider = SelectAll()
        handler = partial(app.Handler, self.fixture.repo, "fixture-form-secret")
        self.server = self.enterContext(running(AddressHTTPServer(ip_address("127.0.0.1"), 0, handler)))

    def run_suite(self, *args):
        with redirect_stdout(StringIO()) as output:
            code = suite.main(["--port", str(self.server.server_port), "--json", *args])
        self.assertNotIn("fixture-form-secret", output.getvalue())
        return code, json.loads(output.getvalue())

    def test_complete_suite_over_actual_http(self):
        code, report = self.run_suite()
        self.assertEqual(code, 0, [(r["id"], r["reasons"]) for r in report["results"] if r["status"] != "PASS"])
        self.assertEqual(report["summary"]["outcomes"], {"PASS":12})
        self.assertEqual(len(suite.CASES), 12)
        self.assertEqual(suite.CASES["T01"]["question"], suite.CASES["T12"]["question"])

    def test_repetition_unavailable_workspace_and_permission_change(self):
        code, report = self.run_suite("--case", "T10", "--repeat", "2")
        self.assertEqual(code, 0)
        self.assertEqual(report["summary"]["outcomes"], {"PASS":2})
        with patch.dict(os.environ, KBFORGE_CHAT_DRAFTS="0"):
            code, report = self.run_suite("--case", "T09", "--repeat", "2")
            self.assertEqual(code, 2)
            self.assertEqual(report["summary"]["outcomes"], {"ERROR":1, "SKIPPED":1})
        def revoke(data):
            os.environ["KBFORGE_CHAT_DRAFTS"] = "0"
            return SelectAll().generate(data)
        self.fixture.engine.provider.generate = revoke
        code, report = self.run_suite("--case", "T09")
        self.assertEqual(code, 2)
        self.assertNotIn("LAMP-0003", str(report["results"]))

    def test_active_publication_switch_invalidates_pending_answer(self):
        repo = self.fixture.repo
        repo.config["publication_destinations"] = {"preview": "../published"}

        def publish():
            return publish_site(repo, "preview", include_pdfs=False, include_api=True, apply=True)[0]

        def change(plan):
            path = repo.article_path("LAMP-0001", "en-US")
            meta, body = load_article(path)
            save_article(path, dict(meta, status="draft", revision=2), body)
            publish()
            return SelectAll().generate(plan)

        site = PublishedSite(publish())
        self.fixture.engine.provider.generate = change
        with self.assertRaisesRegex(ValueError, "Source changed"):
            chat.request_answer("published", site, dict(mode="chat", language="en-US",
                                                        question="brightness", history="[]"))

    def test_rotated_credential_invalidates_pending_answer(self):
        def change(plan):
            os.environ["KNOWLEDGE_REVIEW_KEY"] = "new-test-value"
            return SelectAll().generate(plan)
        self.fixture.engine.provider.generate = change
        self.assertEqual(self.run_suite("--case", "T01")[0], 2)

    def test_original_failures_cannot_pass(self):
        for key, answer in (("T03", "Unknown. Record the indicator state [1]"),
                            ("T04", "Stop using the lamp and request inspection. Reconnect it [1]"),
                            ("T08", "No wireless charging [1]"), ("T01", "24 V [1]")):
            self.assertEqual(suite.evaluate(suite.CASES[key], dict(answer=answer, sources=[], warnings=[]))[0], "FAIL")
