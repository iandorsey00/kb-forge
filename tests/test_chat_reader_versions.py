"""Exercise the two opt-in implementations through real review and trial boundaries."""
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from local_knowledge import reader
from tools import kbforge_pilot as pilot, reader_cases, reader_trial
import test_chat_pinned
from test_network import request


class RevisedPinTest(test_chat_pinned.PinTest):
    """Repeat native, cache, revocation, stale PDF and cross-scope tests on edition 3."""

    def setUp(self):
        self.enterContext(patch.dict(os.environ, KNOWLEDGE_READER_VERSION="edition-3"))
        super().setUp()

    def post(self, **fields):
        if "_evaluation" in fields:
            fields.setdefault("reader_version", "edition-3")
        return super().post(**fields)

    def test_version_bound_locator_and_private_negotiation(self):
        private = dict(_evaluation="z"*40, article=self.meta["id"], revision="1")
        for mode in ("source", "assist"):
            reply = json.loads(self.post(mode=mode)[2])
            self.assertEqual(reply["retrieval"]["reader_version"], 3)
            self.assertNotIn("trace", reply)
            self.assertEqual(self.post(mode=mode, **private)[0], 200)
        with patch.object(self.model, "read", side_effect=AssertionError):
            # Unversioned private clients can only use the edition-2 control.
            self.assertEqual(super().post(**private)[0], 409)
            self.assertEqual(self.post(**private, reader_version="edition-2")[0], 409)
            self.assertEqual(self.post(reader_version="edition-3")[0], 409)
            with patch.dict(os.environ, KNOWLEDGE_READER_VERSION="edition-2"):
                self.assertEqual(self.post()[0], 409)
                self.assertNotEqual(self.locator(), self.token)
                self.assertEqual(self.post(**private)[0], 409)
            for value in ("unsupported", ""):
                with patch.dict(os.environ, KNOWLEDGE_READER_VERSION=value):
                    self.assertFalse(self.locator())
                    self.assertEqual(self.post()[0], 403)

    def test_service_requires_match_and_drops_changed_reader(self):
        headers = {"Authorization": "Bearer " + self.api.keys["review"]}
        for fields in ({}, {"reader_version": "edition-2"}, {"reader_version": "later"}):
            code, _, _ = request(self.api, "/v1/reader", method="POST", headers=headers,
                                 body=json.dumps(dict(fields, version=1)))
            self.assertEqual(code, 409)

        def change_version(data):
            os.environ["KNOWLEDGE_READER_VERSION"] = "edition-2"
            return test_chat_pinned.Writer().read(data)
        with patch.dict(os.environ), patch.object(self.model, "read", change_version):
            self.assertEqual(self.post()[0], 403)

        original = reader.read

        def downgrade(*args, **kwargs):
            result = original(*args, **kwargs)
            result["retrieval"]["reader_version"] = 2
            return result
        with patch.object(reader, "read", downgrade):
            self.assertEqual(self.post(mode="source")[0], 409)

    def test_private_runner_checks_each_boundary(self):
        path = self.root / "fictional.json"
        case = dict(id="local", language="en-US", question="What kit instructions?", scope="review",
                    article=self.meta["id"], revision=self.meta["revision"], status="draft")
        path.write_text(json.dumps([case]), encoding="utf-8")
        args = ["start", "--suite", "reader", "--workspace", str(self.server.server_port),
                "--benchmark", str(path), "--json", "--root", str(self.root / "runs")]
        with redirect_stdout(StringIO()) as out:
            code = pilot.main([*args, "--view", "source", "--reader-version", "edition-2"])
        self.assertEqual(code, 2)
        self.assertEqual(json.loads(out.getvalue())["results"][0]["reasons"], ["HTTP 409"])
        with redirect_stdout(StringIO()) as out:
            self.assertEqual(pilot.main([*args, "--view", "source"]), 3)
        source = self.root/"runs"/json.loads(out.getvalue())["id"]
        with redirect_stdout(StringIO()) as out:
            self.assertEqual(pilot.main([*args, "--view", "assist", "--compare", str(source)]), 3)
        result = json.loads(out.getvalue())
        self.assertEqual((result["corpus"], result["observed_reader_versions"], result["matched"]), ("private", [3], 1))
        self.assertNotRegex(out.getvalue(), "kit instructions|LAMP-0003|z{40}")


class ReaderVersionTrialTest(unittest.TestCase):
    start = ("start", "--suite", "reader", "--deterministic", "--case", "R01")

    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ))
        os.environ.pop("KNOWLEDGE_READER_VERSION", None)

    def cli(self, *args):
        with redirect_stdout(StringIO()) as out:
            status = pilot.main([*args, "--json", "--root", str(self.root)])
        return status, json.loads(out.getvalue())

    def test_paired_views_use_observed_version_and_saved_configuration(self):
        code, source = self.cli(*self.start, "--view", "source")
        self.assertEqual((code, source["observed_reader_versions"]), (0, [2]))
        code, old = self.cli(*self.start, "--view", "assist", "--reader-version", "edition-2")
        self.assertEqual((code, old["observed_reader_versions"]), (0, [2]))
        os.environ["KNOWLEDGE_READER_VERSION"] = "edition-3"
        code, new = self.cli(*self.start, "--view", "assist", "--repeat", "2")
        self.assertEqual((code, new["reader_version"], new["observed_reader_versions"]), (0, "edition-3", [3]))
        self.assertEqual(new["results"][0]["metrics"]["prompt_version"], "edition-2")
        folder = self.root / new["id"]
        with patch.object(pilot, "operation", side_effect=AssertionError):
            for prior in (source, old):
                code, saved = self.cli("results", "--id", new["id"], "--compare", str(self.root/prior["id"]))
                self.assertEqual((code, saved["matched"]), (0, 1))
                first, second = saved["results"]
                self.assertEqual(first["prior_reader_version"], 2)
                self.assertFalse(second["matched"])
                self.assertNotIn("delta_ms", second)
            self.cli("results", "--id", new["id"], "--utf8-report")
            _, compared = self.cli("results", "--id", old["id"], "--compare", str(folder/"summary.json"))
            self.assertFalse(compared["results"][0]["matched"])
            self.assertNotIn("delta_ms", compared["results"][0])
        os.environ["KNOWLEDGE_READER_VERSION"] = "edition-2"
        self.assertEqual(self.cli("resume", "--id", new["id"]), (2, {"error": "configuration"}))

    def test_wrong_or_missing_runtime_revision_is_fatal(self):
        for value in ("", "edition-4"):
            with patch.dict(os.environ, KNOWLEDGE_READER_VERSION=value):
                self.assertEqual(self.cli(*self.start, "--view", "source"), (2, {"error": "configuration"}))
        with redirect_stderr(StringIO()), self.assertRaises(SystemExit):
            self.cli(*self.start, "--view", "source", "--reader-version", "edition-4")
        given = reader_trial.direct(self.root, reader_trial.Imprecise(), "assist")
        response = given(reader_trial.inputs(reader_cases.cases()["R01"]))
        for version in (None, 2):
            response["retrieval"]["reader_version"] = version
            with patch.object(pilot, "operation", return_value=lambda _: response):
                code, bad = self.cli(*self.start, "--view", "assist", "--reader-version", "edition-3",
                                     "--continue-on-case-error", "--repeat", "2")
            self.assertEqual((code, bad["outcomes"]), (2, {"ERROR": 1, "SKIPPED": 1}))
            self.assertEqual(bad["results"][0]["reasons"], ["reader_version"])
            self.assertNotIn("control lead", json.dumps(bad))

    def test_challenge_and_private_cannot_mix(self):
        with redirect_stderr(StringIO()), self.assertRaises(SystemExit):
            self.cli("start", "--suite", "reader", "--workspace", "18775", "--view", "source",
                     "--benchmark", "test.json", "--corpus", "challenge")

    def test_revised_interruption_keeps_completed_case_and_pairs_after_resume(self):
        args = (*self.start, "--case", "R03", "--reader-version", "edition-3")
        code, source = self.cli(*args, "--view", "source")
        self.assertEqual(code, 0)
        original = pilot.operation

        def interrupt(folder, settings):
            send = original(folder, settings)
            def fail_second(payload):
                if payload["language"] == "zh-CN":
                    raise OSError("private")
                return send(payload)
            return fail_second

        with patch.object(pilot, "operation", interrupt):
            code, trial = self.cli(*args, "--view", "assist")
        self.assertEqual((code, trial["outcomes"]), (2, {"PASS": 1, "ERROR": 1}))
        first = self.root/trial["id"]/"case-000000.json"
        original_bytes = first.read_bytes()
        code, resumed = self.cli("resume", "--id", trial["id"], "--compare", str(self.root/source["id"]))
        self.assertEqual((code, resumed["matched"], resumed["observed_reader_versions"]), (0, 2, [3]))
        self.assertEqual(first.read_bytes(), original_bytes)

    def test_comparison_rejects_changed_writer_and_snapshot(self):
        row = dict(status="PASS", trial="A", result=dict(retrieval=dict(generation_calls=1, context=8192),
                                                         trace=dict(writer_digest="x")))
        self.assertEqual(pilot.paired(row, dict(row, trial="B")), {"matched": False})
        other = dict(row, result=dict(row["result"], trace=dict(writer_digest="y")))
        self.assertEqual(pilot.paired(row, other), {"matched": False, "provider_changed": True})

    def test_challenge_saved_versions_and_summary(self):
        args = ("start", "--suite", "reader", "--corpus", "challenge", "--deterministic",
                "--reader-version", "edition-3", "--case", "K01")
        code, source = self.cli(*args, "--view", "source")
        self.assertEqual((code, source["corpus"], source["assessments"]), (0, "challenge", {"source": 1}))
        self.assertEqual(source["results"][0]["metrics"]["generation_calls"], 0)
        code, result = self.cli(*args, "--view", "assist", "--compare", str(self.root/source["id"]))
        self.assertEqual((result["observed_reader_versions"], result["matched"]), ([3], 1))
        self.assertEqual(sum(result["writer_assessments"].values()), 1)
        self.assertEqual(code, 0, result["results"][0]["reasons"])
        self.assertNotIn("ticket", json.dumps(result))
