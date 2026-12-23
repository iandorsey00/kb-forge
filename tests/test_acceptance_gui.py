"""Exercise the local acceptance protocol and the shared report on disk."""
from contextlib import contextmanager
from functools import partial
from http.server import ThreadingHTTPServer
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
from urllib.error import HTTPError
from urllib.request import Request, urlopen
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from acceptance_gui import BrowserHandler, Runner
from kbforge import revision_proposals
from kbforge.collection_restore import preview_restore
from kbforge.repository import Repository
from run_acceptance import ROOT, assisted_workspace, load_report, record_result, report_session
from test_revision_proposals import append, edited_zip


class AcceptanceGUITest(unittest.TestCase):
    def setUp(self):
        self.output = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.runner = Runner(self.output, load_report(self.output), "assisted")
        self.addCleanup(self.runner.close)
        self.token = "fixture-session"
        server = self.enterContext(ThreadingHTTPServer(("127.0.0.1", 0), partial(BrowserHandler, self.runner, self.token)))
        self.base = f"http://127.0.0.1:{server.server_port}"
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.shutdown)

    def call(self, route, data=None, *, token=True, origin=None, host=None):
        headers = {}
        if token:
            headers["X-KB-Acceptance"] = self.token
        if host:
            headers["Host"] = host
        if data is not None:
            headers["Origin"] = self.base if origin is None else origin
            data = data if isinstance(data, bytes) else json.dumps(data).encode("utf-8")
        with urlopen(Request(self.base + route, data=data, headers=headers), timeout=5) as response:
            payload = response.read()
            return json.loads(payload) if response.headers.get_content_type() == "application/json" else payload

    def test_progress_attachments_restart_and_combined_report(self):
        self.assertEqual(self.call("/api/state")["configuration"]["commit"], self.runner.report["identity"]["commit"])
        self.call("/api/navigate", {"task": "collections"})
        self.call("/api/task", {"task": "collections", "status": "NEEDS IMPROVEMENT", "feedback": "中文反馈"})
        raw = (ROOT / "example/articles/FIELD-000001/assets/input-selector.png").read_bytes()
        first = self.call("/api/attach?task=collections", raw)["artifact"]
        second = self.call("/api/attach?task=collections", raw)["artifact"]
        self.assertNotEqual(first, second)
        self.assertEqual(self.call("/api/artifact?file=" + first), raw)
        self.call("/api/remove", {"task": "collections", "file": second})
        self.assertFalse((self.output / second).exists())
        self.call("/api/pause", {})
        resumed = load_report(self.output)
        self.assertEqual(resumed["assisted_cursor"], "collections")
        self.assertEqual(resumed["assisted"][0]["feedback"], "中文反馈")
        self.call("/api/retest", {"task": "collections"})
        self.call("/api/task", {"task": "collections", "status": "PASS", "feedback": "Retested the save panel."})
        record_result(self.runner.report, "automated", {"name": "fictional.example", "status": "PASS", "artifacts": []})
        with (self.output / "artifacts/automated.log").open("w", encoding="utf-8") as log:
            log.write("Synthetic diagnostic\n")
        with ZipFile(BytesIO(self.call("/api/export"))) as report_zip:
            self.assertIsNone(report_zip.testzip())
            report = json.loads(report_zip.read("report.json"))
            self.assertEqual(report["assisted"][0]["status"], "PASS")
            self.assertFalse(report["summary"]["acceptance_complete"])
            self.assertEqual(report["summary"]["assisted_counts"],
                             {"PASS": 1, "PENDING": len(report["expected"]["assisted"]) - 1})
            self.assertEqual(report["history"][0]["result"]["feedback"], "中文反馈")
            self.assertEqual(report_zip.read(first), raw)
            self.assertIn("artifacts/automated.log", report_zip.namelist())
            self.assertIn("Retested the save panel.", report_zip.read("report.md").decode("utf-8"))
        self.call("/api/export")
        files = sorted(self.output.glob("*.zip"))
        self.assertEqual(len(files), 2)
        platform = report["configuration"]["platform"].lower()
        version = report["configuration"]["candidate"].replace(".", r"\.")
        for archive in files:
            self.assertRegex(archive.name, rf"^kb-forge-{version}-acceptance-{platform}-\d{{8}}-\d{{6}}Z-[\w-]+\.zip$")

    def test_revision_proposals_appear_in_runner_and_report(self):
        state = self.call("/api/state")
        cases = {"test_browser.BrowserTest.test_markdown_revision_proposal_round_trip"}
        for method in ("test_full_export_includes_draft_and_retired_editions",
                       "test_conflict_after_review_blocks_entire_set_then_allows_unaffected_article",
                       "test_interrupted_batch_recovers_with_approvals_intact"):
            cases.add(f"test_revision_proposals.RevisionProposalTest.{method}")
        self.assertLessEqual(cases, set(state["case_names"]))
        self.assertLessEqual(cases, set(state["expected"]["automated"]))
        tasks = {task["id"]: task["route"] for task in state["tasks"]}
        self.assertEqual(tasks["revision-proposals"], "/catalog")
        self.assertEqual(tasks["revision-conflict"], "/revision-proposals")
        self.assertLessEqual({"revision-proposals", "revision-conflict"}, set(state["expected"]["assisted"]))

    def test_consolidated_export_includes_both_reports_and_console_traceback(self):
        folder = self.output / "acceptance"
        folder.mkdir()
        report = load_report(folder)
        record_result(report, "assisted", {"id": "collections", "name": "Collections", "status": "PASS",
                                           "feedback": "Fictional review", "artifacts": []})
        runner = Runner(folder, report, "assisted")
        regression = self.output / "regression"
        regression.mkdir()
        (regression / "report.json").write_text(json.dumps({"identity": report["identity"]}), encoding="utf-8")
        (regression / "report.md").write_text("# Fictional regression result\n", encoding="utf-8")
        console_log = self.output / "automated-console.log"
        console_log.write_bytes(b"Fictional traceback.\r\n")
        (self.output / "fixture-secret.txt").write_text("Fictional unrelated fixture\n", encoding="utf-8")
        package = runner.export()
        self.assertRegex(package.name, r"-verification-[a-z]+-\d{8}-\d{6}Z-")
        with ZipFile(package) as bundle:
            self.assertIsNone(bundle.testzip())
            self.assertEqual(json.loads(bundle.read("acceptance/report.json"))["assisted"][0]["status"], "PASS")
            self.assertEqual(json.loads(bundle.read("regression/report.json"))["identity"], report["identity"])
            self.assertEqual(bundle.read("automated-console.log"), console_log.read_bytes())
            self.assertNotIn("fixture-secret.txt", bundle.namelist())

    def test_rejects_requests_without_session_and_unsafe_artifacts(self):
        for route, data, kwargs, expected in [
            ("/api/state", None, {"token": False}, 403),
            ("/api/state", None, {"host": "example.invalid"}, 403),
            ("/api/navigate", {"task": "collections"}, {"origin": "http://example.invalid"}, 403),
            ("/api/artifact?file=../private.txt", None, {}, 400),
            ("/api/attach?task=collections", b"<svg/onload=alert(1)>", {}, 400),
            ("/api/navigate", {"task": "../outside"}, {}, 400),
        ]:
            with self.subTest(route=route, kwargs=kwargs):
                with self.assertRaises(HTTPError) as error:
                    self.call(route, data, **kwargs)
                with error.exception:
                    self.assertEqual(error.exception.code, expected)
        self.assertFalse((self.output / "artifacts").exists())

    def test_report_cannot_resume_with_different_fixtures(self):
        report = self.runner.report.copy()
        report["identity"] = {**report["identity"], "fixture": "changed"}
        (self.output / "report.json").write_text(json.dumps(report), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "different source or fixtures"):
            load_report(self.output)

    def test_reports_allow_one_writer_and_unlock_after_exit(self):
        with report_session(self.output):
            with self.assertRaisesRegex(ValueError, "Another acceptance runner"):
                with report_session(self.output):
                    self.fail("Both runners obtained the report lock.")
        with report_session(self.output):
            self.assertEqual(load_report(self.output)["fixture_id"], self.runner.report["fixture_id"])

    def test_isolated_fixture_and_update_boundary(self):
        if not self.runner.ready:
            self.skipTest("Pandoc is required to build the isolated test workspace.")
        with assisted_workspace(self.output, self.runner.report) as (base, package):
            self.assertTrue(package.is_relative_to(self.output / "fixture"))
            with ZipFile(package) as archive:
                self.assertIn("collection/kbforge.yaml", archive.namelist())
                self.assertIn("collection/articles/FIELD-000001/zh-CN.md", archive.namelist())
            self.assertEqual(preview_restore(package, package.with_name("Restored fictional collection")).name,
                             "Northshore Field Services")
            with urlopen(base + "/health", timeout=5) as response:
                self.assertEqual(response.status, 200)
                self.assertIn("frame-ancestors 'none'", response.headers["Content-Security-Policy"])
            with self.assertRaises(HTTPError) as error:
                urlopen(base + "/updates", timeout=5)
            self.assertEqual(error.exception.code, 405)
            error.exception.close()
            repo = Repository(package.parent / "collection")
            batch, export = revision_proposals.create_export(repo, ["FIELD-000001/en-US"])
            proposal = edited_zip(export, {("FIELD-000001", "en-US"): append})
            revision_proposals.stage_upload(repo, batch, "0", proposal)
            revision_proposals.decide(repo, batch, "1", "FIELD-000001", "approved")
        with assisted_workspace(self.output, load_report(self.output), frame_origin=self.base) as (base, same_package):
            self.assertEqual(same_package, package)
            self.runner.package = package
            self.assertEqual(self.call("/api/fixture"), package.read_bytes())
            with urlopen(base + "/health", timeout=5) as response:
                self.assertTrue(response.headers["Content-Security-Policy"].endswith("frame-ancestors " + self.base))
            with urlopen(base + f"/revision-proposals?batch={batch}", timeout=5) as response:
                self.assertIn(b"Apply 1 approved article", response.read())
        with self.assertRaisesRegex(ValueError, "loopback runner"):
            with assisted_workspace(self.output, self.runner.report, frame_origin="https://example.invalid"):
                self.fail("An external origin could embed the test workspace.")

    def test_preparation_is_observable_and_retryable(self):
        preparing = Event()
        finish = Event()

        @contextmanager
        def failing_workspace(*args, **kwargs):
            preparing.set()
            finish.wait(5)
            raise ValueError("Fictional fixture build failed.")
            yield

        @contextmanager
        def ready_workspace(*args, **kwargs):
            yield self.base, self.output / "fixture.zip"

        self.assertEqual(self.call("/api/state")["preparation"], "not_prepared")
        with patch("acceptance_gui.shutil.which", return_value="pandoc"):
            with patch("acceptance_gui.assisted_workspace", failing_workspace):
                self.call("/api/prepare", {})
                try:
                    self.assertTrue(preparing.wait(5))
                    active = self.runner.worker
                    self.assertEqual(self.call("/api/state")["preparation"], "preparing")
                    self.call("/api/prepare", {})
                    self.assertIs(self.runner.worker, active)
                finally:
                    finish.set()
                    self.runner.worker.join(5)
            state = self.call("/api/state")
            self.assertEqual(state["preparation"], "failed")
            self.assertIn("Fictional fixture", state["preparation_error"])
            with patch("acceptance_gui.assisted_workspace", ready_workspace):
                self.call("/api/prepare", {})
                self.runner.worker.join(5)
        self.assertEqual(self.call("/api/state")["preparation"], "ready")
        self.assertFalse(self.call("/api/state")["summary"]["assisted_accepted"])
