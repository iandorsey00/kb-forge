"""Exercise the local acceptance protocol and the shared report on disk."""
from functools import partial
from http.server import ThreadingHTTPServer
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.error import HTTPError
from urllib.request import Request, urlopen
import unittest
from zipfile import ZipFile

from acceptance_gui import BrowserHandler, Runner
from run_acceptance import ROOT, assisted_workspace, load_report, record_result, report_session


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
        self.call("/api/navigate", {"task": "author"})
        self.call("/api/task", {"task": "author", "status": "NEEDS IMPROVEMENT", "feedback": "中文反馈"})
        raw = (ROOT / "example/articles/FIELD-000001/assets/input-selector.png").read_bytes()
        first = self.call("/api/attach?task=author", raw)["artifact"]
        second = self.call("/api/attach?task=author", raw)["artifact"]
        self.assertNotEqual(first, second)
        self.assertEqual(self.call("/api/artifact?file=" + first), raw)
        self.call("/api/remove", {"task": "author", "file": second})
        self.assertFalse((self.output / second).exists())
        self.call("/api/pause", {})
        resumed = load_report(self.output)
        self.assertEqual(resumed["assisted_cursor"], "author")
        self.assertEqual(resumed["assisted"][0]["feedback"], "中文反馈")
        self.call("/api/retest", {"task": "author"})
        self.call("/api/task", {"task": "author", "status": "PASS", "feedback": "Retested the save panel."})
        record_result(self.runner.report, "automated", {"name": "fictional.example", "status": "PASS", "artifacts": []})
        with (self.output / "artifacts/automated.log").open("w", encoding="utf-8") as log:
            log.write("Synthetic diagnostic\n")
        with ZipFile(BytesIO(self.call("/api/export"))) as report_zip:
            self.assertIsNone(report_zip.testzip())
            report = json.loads(report_zip.read("report.json"))
            self.assertEqual(report["assisted"][0]["status"], "PASS")
            self.assertFalse(report["summary"]["acceptance_complete"])
            self.assertEqual(report["summary"]["assisted_counts"], {"PASS": 1, "PENDING": 3})
            self.assertEqual(report["history"][0]["result"]["feedback"], "中文反馈")
            self.assertEqual(report_zip.read(first), raw)
            self.assertIn("artifacts/automated.log", report_zip.namelist())
            self.assertIn("Retested the save panel.", report_zip.read("report.md").decode("utf-8"))

    def test_rejects_requests_without_session_and_unsafe_artifacts(self):
        for route, data, kwargs, expected in [
            ("/api/state", None, {"token": False}, 403),
            ("/api/state", None, {"host": "example.invalid"}, 403),
            ("/api/navigate", {"task": "author"}, {"origin": "http://example.invalid"}, 403),
            ("/api/artifact?file=../private.txt", None, {}, 400),
            ("/api/attach?task=author", b"<svg/onload=alert(1)>", {}, 400),
            ("/api/navigate", {"task": "../outside"}, {}, 400),
        ]:
            with self.subTest(route=route, kwargs=kwargs), self.assertRaises(HTTPError) as error:
                self.call(route, data, **kwargs)
            self.assertEqual(error.exception.code, expected)
            error.exception.close()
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
                self.assertIn("en-US.md", archive.namelist())
            with urlopen(base + "/health", timeout=5) as response:
                self.assertEqual(response.status, 200)
            with self.assertRaises(HTTPError) as error:
                urlopen(base + "/updates", timeout=5)
            self.assertEqual(error.exception.code, 405)
            error.exception.close()
        with assisted_workspace(self.output, load_report(self.output)) as (_, same_package):
            self.assertEqual(same_package, package)
