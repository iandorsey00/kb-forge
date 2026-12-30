"""Scale, applicability, observability and adversarial selection without a GPU."""
from contextlib import redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from local_knowledge import Engine, chunks
from local_knowledge.__main__ import Ollama
from test_chat_reliability import SelectAll
from tools import kbforge_technical_acceptance as runner
from tools.technical_cases import CASES, article, collection


class TechnicalTest(unittest.TestCase):
    def setUp(self):
        self.model = SelectAll()
        self.engine = Engine(self.model)

    def ask(self, docs, question, history=(), language="en-US", scope="review"):
        return self.engine.ask(scope, docs, language, question, history, diagnostics=True)

    def test_scale_including_negative_controls(self):
        docs = collection()
        self.assertGreaterEqual(len(docs), 200)
        size = len(list(chunks(docs, "review", "en-US")))
        self.assertTrue(1500 <= size <= 2000)
        with patch.object(self.model, "generate", wraps=self.model.generate) as generate:
            for name, case in CASES.items():
                with self.subTest(name=name):
                    generate.reset_mock()
                    result = self.ask(docs, case.question, language=case.language)
                    self.assertEqual(runner.evaluate(case, result, real=False), [], result["answer"])
                    data = result["retrieval"]
                    self.assertEqual(generate.call_count, int(case.path == "selection"))
                    self.assertEqual(bool(data["safety_reason"]), case.path == "safety")
                    if name.startswith("T"):
                        self.assertEqual(data["passages"], size)
                        self.assertLess(data["filtered"], data["candidates"])
                        self.assertTrue(data["rejected"])
                        if name == "T01":
                            self.assertEqual(data["cache_misses"], size)
                        else:
                            self.assertEqual(data["cache_hits"], size)
                            self.assertEqual(data["embedding_requests"], 1)
        for name, case in CASES.items():
            if name.startswith("T"):
                with self.subTest(removed=name):
                    reduced = [d for d in docs if d["id"] not in (case.source, "COPY")]
                    result = self.ask(reduced, case.question)
                    self.assertEqual(result["retrieval"]["path"], "abstain", result["answer"])
                    self.assertFalse(result["sources"])

    def test_draft_only_answer_unavailable_to_published(self):
        result = self.ask(collection(), CASES["T04"].question, scope="published")
        self.assertNotIn("DATA", json.dumps(result))
        self.assertFalse(result["sources"])

    def test_hazard_controls_and_history(self):
        docs = [article("SAFE", "Mixer", ("Noise", "If loud grinding persists after cleaning, stop using the mixer. Contact service."),
                        ("Smoke", "If smoke appears, shut down immediately. Request inspection."))]
        for question in ("Can I start cleaning the mixer?", "No loud grinding after cleaning.",
                         "No smoke.", "There is no longer smoke.", "Smoke is not present.",
                         "Grinding after cleaning.", "Loud grinding.", "It is not smoking."):
            with self.subTest(question=question):
                result = self.ask(docs, question)
                self.assertNotIn("stop using", result["answer"])
                self.assertNotIn("shut down", result["answer"])
                self.assertNotEqual(result["retrieval"]["path"], "safety")
        for question in ("I see smoke.", "Should I restart? There is smoke.",
                         "Loud grinding after cleaning and a broken switch."):
            with self.subTest(question=question):
                result = self.ask(docs, question)
                self.assertEqual(result["retrieval"]["path"], "safety")
                self.assertFalse(result["retrieval"]["generation_attempted"])
                self.assertRegex(result["answer"], "inspection|Contact service")
        self.assertEqual(self.ask(docs, "Should I continue?", ["It is smoking."])["retrieval"]["path"], "safety")
        self.assertFalse(self.ask(docs, "It is no longer smoking.", ["Smoke!"])["sources"])

    def test_ordinary_shutdown_prohibition_state_and_automatic_setting(self):
        for text in ("To install the module, shut down the unit.",
                     "If the update stalls, do not shut down the unit.",
                     "The unit is powered off when the light goes out.",
                     "If the signal is missing, automatic power-off shuts down the unit.",
                     "When installing firmware, never shut down the unit.",
                     "If smoke appears, do not shut down the unit.",
                     "If the unit does not turn on, check the breaker."):
            with self.subTest(text=text):
                result = self.ask([article("A", "Unit", ("Controls", text))], text)
                self.assertNotEqual(result["retrieval"]["path"], "safety")
        doc = article("A", "Unit", ("Firmware", "Do not shut down during the firmware update."))
        result = self.ask([doc], "Can I shut down during the firmware update?")
        self.assertEqual(result["retrieval"]["path"], "selection")
        self.assertIn("Do not shut down", result["answer"])

    def test_identified_model_and_cross_language(self):
        docs = [article("A", "Wren X5", ("Heat", "If overheating persists, stop using the unit.")),
                article("B", "Wren X6", ("Heat", "If overheating persists, stop using the motor. Call maintenance."))]
        answer = self.ask(docs, "My Wren X6 is overheating.")["answer"]
        self.assertIn("maintenance", answer)
        self.assertNotIn("unit", answer)
        docs[0].update(title="Other", products=["Aster"])
        docs[1].update(title="User guide", products=["Birch"])
        self.assertEqual(self.ask(docs, "Aster overheating")["sources"][0]["id"], "A")
        self.assertFalse(self.ask(docs, "Aster overheating", language="zh-CN")["sources"])
        result = self.ask(collection(), "显示屏没有冒烟。", language="zh-CN")
        self.assertNotEqual(result["retrieval"]["path"], "safety")

    def test_complete_warning_near_chunk_edge_and_low_semantic_rank(self):
        warning = "If sparks appear, stop using the motor. Contact a technician for inspection."
        doc = article("M", "Motor", ("PDF page 9", "Routine test. " * 68 + warning + " Other text." * 80))
        distractors = [article(f"X{i}", "Tool", ("Sparks", f"Restart after test {i} for sparks.")) for i in range(15)]
        with patch.object(self.model, "embed", side_effect=lambda texts: [
                [-1, 0] if "stop using" in t else [1, 0] for t in texts]):
            result = self.ask([*distractors, doc], "Sparks after test. Restart?")
        self.assertEqual(result["answer"], warning + " [1]")
        self.assertEqual(result["sources"][0]["id"], "M")

    def test_orphans_and_unrelated_children(self):
        doc = article("X", "Manual", ("Airflow", "Warning: Isolate power before cleaning the grille."),
                      ("Airflow / Cleaning", "Brush the grille gently."),
                      ("Airflow / Calibration", "Set the trim to zero."),
                      ("Grille", "2."), ("Grille", "To clean the grille,"))
        answer = self.ask([doc], "How do I clean the grille?")["answer"]
        self.assertIn("Isolate", answer)
        self.assertIn("Brush", answer)
        self.assertNotRegex(answer, "trim|2\\.|To clean")

    def test_ollama_metrics_and_privacy(self):
        model = Ollama()
        engine = Engine(model)
        docs = [article("PRIVATE", "Private", ("Setup", "Insert the cartridge."))]
        def call(action, **payload):
            if action == "tags":
                return {"models": [{"name": model.embedding, "digest": "private_digest"}]}
            if action == "embed":
                return {"embeddings": [[1, 0] for _ in payload["input"]]}
            if action == "chat":
                return {"done": True, "model": "actual:9b",
                        "message": {"content": '{"outcome":"answer","claims":["1"]}'}}
            return {}
        with patch.object(model, "call", side_effect=call) as calls:
            data = engine.ask("review", docs, "en-US", "Insert the cartridge?", diagnostics=True)["retrieval"]
            self.assertEqual(data["generation_model"], "actual:9b")
            self.assertTrue(data["generation_completed"])
            self.assertEqual(data["embedding_requests"], 2)
            self.assertEqual([c.args[0] for c in calls.call_args_list].count("chat"), 1)
            self.assertNotRegex(json.dumps(data).lower(), "cartridge|private|insert")
            with patch.dict(os.environ, KNOWLEDGE_DIAGNOSTICS="0"):
                normal = engine.ask("review", docs, "en-US", "Insert the cartridge?")
                self.assertEqual(set(normal["retrieval"]), {"candidates", "scores"})
        with patch.object(self.model, "generate", side_effect=TimeoutError):
            data = self.ask(docs, "Insert the cartridge?")["retrieval"]
            self.assertTrue(data["generation_attempted"])
            self.assertFalse(data["generation_completed"])
            self.assertEqual(data["abstention"], "generation_unavailable")

    def test_actual_chat_boundary_and_repetitions_with_loopback_double(self):
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        from test_network import running

        calls = []

        class LocalDouble(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def reply(self, data):
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps(data).encode())

            def do_GET(self):
                self.reply({"models": [{"name": "embedding:test", "digest": "local-test"}]})

            def do_POST(self):
                data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if self.path == "/api/show":
                    self.reply({})
                elif self.path == "/api/embed":
                    self.reply({"embeddings": [[1, 0] for _ in data["input"]]})
                elif self.path == "/api/chat":
                    calls.append(data["model"])
                    ids = data["format"]["properties"]["claims"]["items"]["enum"]
                    content = json.dumps({"outcome": "answer", "claims": ids})
                    self.reply(dict(model="planner:test", done=True, message=dict(content=content)))
                else:
                    self.send_error(404)

        with running(ThreadingHTTPServer(("127.0.0.1", 0), LocalDouble)) as server, \
                patch.dict(os.environ, OLLAMA_LOCAL_PORT=str(server.server_port), KNOWLEDGE_MODEL="planner:test",
                           KNOWLEDGE_EMBED="embedding:test"), redirect_stdout(StringIO()) as output:
            code = runner.main(["--ollama", "--repeat", "2", "--details"])
        report = json.loads(output.getvalue())
        self.assertEqual(code, 0, [r for r in report["results"] if r["acceptance"] != "PASS"])
        self.assertEqual(report["totals"], {"PASS": len(CASES) * 2})
        self.assertEqual(calls, ["planner:test"] * 14)
        self.assertNotRegex(output.getvalue(), "PrismCast|HDMI|Vega")

    def test_conditional_procedures_and_prerequisite_scope(self):
        for line in ("When using HDMI, do not use the service jack.",
                     "If the display is powered off, do not restart during installation.",
                     "If you see smoke, never shut down during the update."):
            doc = article("X", "Manual", ("Service", line))
            self.assertNotEqual(self.ask([doc], line)["retrieval"]["path"], "safety")
        warning = "Stop operating the lathe if sparks appear. Call the technician."
        doc = article("LATHE", "Workshop", ("Safety", warning))
        self.assertEqual(self.ask([doc], "I see sparks.")["answer"], warning + " [1]")

    def test_multi_part_and_mixed_procedure(self):
        docs = [article("C", "Field installation", ("Probe", "Connect the probe to the green port."),
                        ("Sensor", "Secure the sensor to the collar."))]
        answer = self.ask(docs, "Where should I connect the probe and secure the sensor?")["answer"]
        self.assertIn("green port.", answer)
        self.assertIn("collar.", answer)
        partial = self.ask(docs, "Where should I connect the probe and calibrate the transducer?")["answer"]
        self.assertIn("green port.", partial)
        self.assertIn("remaining", partial)

    def test_runner_private_file_and_execution_are_separate(self):
        path = Path(self.enterContext(TemporaryDirectory())) / "results.json"
        result = self.ask(collection(), CASES["T03"].question)
        result["retrieval"]["generation_model"] = "local:9b"
        with patch.object(runner, "review_token", return_value="private-token"), \
                patch.object(runner, "request", return_value=json.dumps(result)), redirect_stdout(StringIO()) as out:
            code = runner.main(["--workspace", "18775", "--case", "T03", "--details", "--save", str(path)])
        self.assertEqual(code, 3)
        self.assertNotRegex(out.getvalue(), "HDMI|private-token")
        self.assertNotIn("private-token", path.read_text(encoding="utf-8"))
        row = json.loads(path.read_bytes())[0]
        self.assertEqual((row["execution"], row["acceptance"]), ("OK", "REVIEW"))
        self.assertIn("HDMI", row["answer"])
        result["answer"] += " Shut down now."
        self.assertTrue(runner.evaluate(CASES["T03"], result))
