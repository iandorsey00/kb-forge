"""Mechanical checks and operator controls, all on disposable fictional data."""
from contextlib import redirect_stdout
from copy import deepcopy
from functools import partial
from io import StringIO
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event, Thread
from time import monotonic, sleep
import unittest
from unittest.mock import patch

from kbforge import app, chat_feed
from kbforge.network import AddressHTTPServer
from kbforge.publishing import export_html
from kbforge.repository import load_article, save_article
from local_knowledge import Engine
from tools import benchmark, kbforge_pilot as pilot, reader_cases, reader_trial
import test_chat
from test_network import running
from test_pdf_import import PDF_TOOLS, fictional_pdf


class ReaderTrialTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.tasks = reader_cases.cases()

    def cli(self, *args):
        with redirect_stdout(StringIO()) as output:
            code = pilot.main([*args, "--root", str(self.root), "--json"])
        return code, json.loads(output.getvalue())

    def test_full_trial_and_saved_results(self):
        with patch.object(pilot.Ollama, "call", side_effect=AssertionError("no provider")):
            code, source = self.cli("start", "--suite", "reader", "--view", "source", "--ollama")
        self.assertGreaterEqual(len(reader_cases.EDITIONS), 24)
        self.assertGreaterEqual(len(self.tasks), 36)
        self.assertEqual((code, source["outcomes"]), (0, {"PASS": len(self.tasks)}))
        code, assisted = self.cli("start", "--suite", "reader", "--view", "assist", "--deterministic")
        self.assertEqual(code, 0, [r["id"] + str(r["reasons"]) for r in assisted["results"] if r["status"] != "PASS"])
        self.assertEqual(assisted["outcomes"], source["outcomes"])
        self.assertNotRegex(json.dumps(assisted), "Crane|Beryl|FIELD-|control lead|original_html")
        self.assertEqual(assisted["semantic"], "REVIEW")
        self.assertFalse(assisted["retrieval"])
        metrics = {r["id"]: r["metrics"] for r in assisted["results"]}
        self.assertGreater(metrics["R02"]["recovered"], 0)
        self.assertEqual(metrics["R02"]["accepted"], 0)
        self.assertGreater(metrics["R39"]["accepted"], 0)
        with patch.object(pilot, "operation", side_effect=AssertionError("no regeneration")):
            code, saved = self.cli("results", "--id", assisted["id"], "--private",
                                   "--compare", str(self.root / source["id"]), "--case", "R34")
        self.assertEqual(code, 0)
        row, = saved["results"]
        self.assertTrue(row["matched"])
        self.assertIn("[1]", row["result"]["answer"])

    def test_independent_corruption_detection(self):
        send = reader_trial.direct(self.root, reader_trial.Imprecise(), "assist")
        good = send(reader_trial.inputs(self.tasks["R02"]))
        self.assertEqual(benchmark.reader(self.tasks["R02"], good, "assist", False)[0], "PASS")
        for mutate in (
            lambda r: r["sources"][0].update(url=r["edition"]["url"] + "#wrong"),
            lambda r: r["sources"][0].update(revision=800),
            lambda r: r["edition"].update(products=["wrong equipment"]),
            lambda r: r["retrieval"].update(query_calls=1),
            lambda r: r["retrieval"].update(accepted=0, verified_claims=1),
            lambda r: r["claims"][1].update(source=3),
            lambda r: r.update(answer=r["answer"] + " RMA approved."),
            lambda r: r["trace"].update(feed=[]),
            lambda r: r["trace"].update(spans=[]),
            lambda r: r["trace"].update(original_html="<article>unrelated</article>"),
            lambda r: r["claims"].reverse(),
            lambda r: r["claims"].pop(),
            lambda r: r["claims"].pop(0)
        ):
            bad = deepcopy(good)
            mutate(bad)
            self.assertEqual(benchmark.reader(self.tasks["R02"], bad, "assist", False)[0], "FAIL")
        result = send(reader_trial.inputs(self.tasks["R05"]))
        for row in [result["claims"][0], result["sources"][0], result["trace"]["spans"][0]]:
            for key in ("text", "excerpt"):
                if key in row:
                    row[key] = row[key].replace("Low", "tmp").replace("High", "Low").replace("tmp", "High")
        result["answer"] = "\n".join([result["notice"]] + [c["text"] for c in result["claims"]])
        self.assertIn("row_association", benchmark.reader(self.tasks["R05"], result, "assist", False)[1])

    def test_edition_export(self):
        repo = reader_cases.install(self.root / "collection")
        site = self.root / "published"
        export_html(repo, site, include_api=True, include_pdfs=False)
        records = json.loads((site/"api/v1/catalog.json").read_bytes())["articles"]
        self.assertEqual(len(records), len(reader_cases.EDITIONS)-1)
        self.assertEqual({r["language"] for r in records}, {"zh-CN", "en-US"})
        self.assertNotIn("FIELD-021", {r["id"] for r in records})
        self.assertFalse(any("spans" in r for r in records))

    @unittest.skipUnless(PDF_TOOLS, "Requires local Poppler")
    def test_synthetic_pdf_keeps_digest_and_pages(self):
        repo = reader_cases.install(self.root/"manual")
        path = repo.article_path("FIELD-003", "zh-CN")
        meta, body = load_article(path)
        repo.templates["original"] = dict(presentation="original-pdf", sections=[])
        save_article(path, dict(meta, original_pdf="import.pdf", type="original"), body)
        (path.parent/"assets").mkdir()
        (path.parent/"assets/import.pdf").write_bytes(fictional_pdf(text_pages=(
            ("Two channel recorder log", "Place both probes on the cards."),
            ("Confirm that both tracks have been recorded.",))))
        doc = next(chat_feed.review(repo, "zh-CN", True, [], structured=True))
        self.assertTrue(doc["attachment_digest"])
        pages = [s for s in doc["spans"] if s["kind"] == "pdf"]
        self.assertEqual([p["page"] for p in pages], [1, 2])
        self.assertIn("both tracks", pages[1]["text"])
        self.assertTrue(pages[1]["url"].endswith("#page=2"))

    def test_private_http_manual_inputs_and_redaction(self):
        fixture = test_chat.ChatTest()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        fixture.repo = reader_cases.install(self.root / "private")
        provider = reader_trial.Imprecise()
        fixture.engine = Engine(provider)
        fixture.start()
        server = self.enterContext(running(AddressHTTPServer(test_chat.LOCAL, 0,
            partial(app.Handler, fixture.repo, "form-token"))))
        self.enterContext(patch.dict(os.environ, KBFORGE_EVALUATION_KEY="q"*40,
                                     KNOWLEDGE_READER="1", KBFORGE_CHAT_READER="1"))
        path = self.root/"input.json"
        path.write_text(json.dumps([dict(self.tasks["R01"], forbidden=["grade-only"])]), encoding="utf-8")
        args = ["start", "--suite", "reader", "--workspace", str(server.server_port), "--benchmark", str(path)]
        code, report = self.cli(*args, "--view", "source")
        self.assertEqual(code, 3, report)
        self.assertEqual(provider.calls, 0)
        with patch.object(provider, "read", wraps=provider.read) as read:
            code, assisted = self.cli(*args, "--view", "assist")
        self.assertEqual(code, 3, assisted)
        self.assertEqual(assisted["outcomes"], {"REVIEW": 1})
        self.assertNotRegex(str(read.call_args), "grade-only|R01|forbidden|FIELD-001")
        self.assertNotRegex(json.dumps(assisted), "grade-only|control lead|Beryl")
        for folder in (self.root/report["id"], self.root/assisted["id"]):
            for file in folder.rglob("*.json"):
                self.assertNotRegex(file.read_text("utf-8"), "form-token|q{40}")
        os.environ["KBFORGE_CHAT_READER"] = "0"
        code, failed = self.cli(*args, "--view", "assist")
        self.assertEqual(code, 2)
        self.assertEqual(failed["stage"], "failed")
        self.assertEqual(provider.calls, 1)

    def test_cancel_busy_timeout_resume_and_config_change(self):
        entered, release = Event(), Event()
        def blocking(_):
            entered.set()
            release.wait(20)
            return {}
        reports = []
        args = ["start", "--suite", "reader", "--deterministic", "--case", "R01", "--view", "source"]
        with patch.object(pilot, "operation", return_value=blocking):
            worker = Thread(target=lambda: reports.append(self.cli(*args)))
            worker.start()
            try:
                self.assertTrue(entered.wait(10))
                folder, = [f for f in self.root.iterdir() if f.is_dir()]
                self.assertEqual(self.cli("resume", "--id", folder.name)[1], {"error":"busy"})
                self.assertEqual(self.cli("cancel", "--id", folder.name)[1]["stage"], "cancel_requested")
                worker.join(5)
                self.assertFalse(worker.is_alive())
            finally:
                release.set()
        self.assertEqual(reports[0][1]["stage"], "canceled")
        self.assertEqual(self.cli("resume", "--id", folder.name)[0], 0)
        self.assertEqual(len(list(folder.glob("attempt-*/case-*.json"))), 2)
        with (folder/"config.json").open("a", encoding="utf-8") as stream:
            stream.write(" ")
        self.assertEqual(self.cli("resume", "--id", folder.name), (2, {"error": "configuration"}))
        release.clear()
        try:
            with patch.object(pilot, "operation", return_value=blocking):
                code, report = self.cli(*args, "--timeout", "1")
                self.assertEqual(code, 2)
                self.assertEqual(report["results"][0]["reasons"], ["timeout"])
        finally:
            release.set()

    def test_detach_acknowledges_and_reports_real_completion(self):
        result = subprocess.run([sys.executable, "-B", pilot.__file__, "start", "--suite", "reader",
                                 "--view", "source", "--deterministic", "--case", "R01",
                                 "--detach", "--json", "--root", str(self.root)], capture_output=True,
                                timeout=35, check=True)
        launch = json.loads(result.stdout)
        self.assertTrue(launch["acknowledged"])
        deadline = monotonic()+30
        while monotonic() < deadline:
            state = pilot.status(self.root/launch["id"])
            if state["stage"] in pilot.TERMINAL:
                break
            sleep(.1)
        self.assertEqual(state["stage"], "complete")
        self.assertEqual(state["exit_code"], 0)
        self.assertEqual(state["counts"], {"PASS":1})
        self.assertEqual(state["attempt"], launch["attempt"])
        self.assertRegex(state["elapsed"], r"\d\d:\d\d:\d\d")
