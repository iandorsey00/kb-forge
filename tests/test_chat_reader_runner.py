"""Completed writer errors, integrity failures and presentation in the durable pilot."""
from contextlib import redirect_stderr, redirect_stdout
from copy import deepcopy
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from tools import kbforge_pilot as pilot, reader_cases, reader_trial


class ReaderRunnerTest(unittest.TestCase):
    start = ("start", "--suite", "reader", "--view", "assist", "--ollama", "--case", "R01")
    proceed = "--continue-on-case-error"

    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.digest = "first"
        self.calls = 0
        self.response = dict(outcome="answer", claims=[
            dict(key="s1", text="The control lead sends trigger events to the workstation.")])
        self.enterContext(patch.object(pilot.Ollama, "call", side_effect=self.ollama))

    def ollama(self, action, **payload):
        if action == "tags":
            return dict(models=[dict(name=pilot.Ollama().model, digest=self.digest)])
        if action == "show":
            return {}
        self.assertEqual(action, "chat")
        self.calls += 1
        return dict(message=dict(content=json.dumps(self.response), thinking="never store me"),
                    done=True, done_reason="stop", prompt_eval_count=311, eval_count=45)

    def cli(self, *args, text=False):
        with redirect_stdout(StringIO()) as stream:
            status = pilot.main([*args, "--root", str(self.root)] + ([] if text else ["--json"]))
        return status, json.loads(stream.getvalue())

    def test_continue_without_retry_and_resume_only_error(self):
        self.response["outcome"] = "unknown"
        args = (*self.start, "--case", "R04", "--capture-proposals")
        code, report = self.cli(*args)
        self.assertEqual((code, report["outcomes"]), (2, {"ERROR": 1, "SKIPPED": 1}))
        self.assertFalse(report["evaluation_complete"])
        code, report = self.cli(*args, self.proceed)
        self.assertEqual((code, report["outcomes"]), (2, {"ERROR": 1, "PASS": 1}))
        self.assertEqual((report["stage"], report["evaluation_complete"]), ("failed", True))
        self.assertEqual(self.calls, 2)  # R04 uses no writer. Neither R01 was retried.
        rid = report["id"]
        folder = self.root / rid
        state = pilot.status(folder)
        self.assertEqual((state["exit_code"], state["counts"]), (2, report["outcomes"]))
        self.assertEqual((state["completed"], state["attempted"]), (1, 2))
        self.assertIn("ERROR", pilot.compact(state))
        self.assertNotRegex(json.dumps(report), "never store|workstation|Beryl|original_html")
        first = report["results"][0]
        self.assertEqual(first["classification"], "invalid_generation")
        metrics = first["metrics"]
        self.assertTrue(metrics["outcome_claim_conflict"])
        self.assertEqual(metrics["response_issue"], "outcome_claim_conflict")
        self.assertEqual(metrics["returned_outcome"], "unknown")
        self.assertEqual(metrics["populated_claims"], 1)
        self.assertEqual(metrics["request_bytes"], metrics["packet_bytes"])
        self.assertEqual((metrics["prompt_eval_count"], metrics["eval_count"]), (311, 45))
        self.assertIn("first_invalid_generation", report["latency_ms"])
        code, detail = self.cli("results", "--id", rid, "--private", "--case", "R01")
        self.assertEqual(code, 2)
        self.assertEqual(detail["results"][0]["result"]["trace"]["proposal"], self.response)
        self.assertNotIn("never store", json.dumps(detail))
        self.response["outcome"] = "answer"
        code, resumed = self.cli("resume", "--id", rid)
        self.assertEqual((code, resumed["outcomes"]), (0, {"PASS": 2}))
        self.assertEqual(self.calls, 3)
        self.assertEqual(len(list(folder.glob("attempt-*/case-*.json"))), 3)
        self.assertEqual(json.loads((folder / f"attempt-{state['attempt']}" / "case-000000.json").read_bytes())["status"], "ERROR")

    def test_completed_parse_failure_vs_unavailable_or_truncated_provider(self):
        args = (*self.start, self.proceed, "--case", "R04")
        for response, should_continue, issue in (
            (dict(done=True, message=dict(content="{")), True, "malformed_json"),
            (dict(done=True, done_reason="length", message=dict(content="{")), False, "truncated"),
            (dict(done=False, message=dict(content="")), False, "incomplete_response"),
            (dict(done=True, model="unexpected", message=dict(content="")), False, "model_mismatch"),
            (OSError("private infrastructure error"), False, "provider_failure"),
        ):
            with self.subTest(issue=issue):
                def transport(action, **payload):
                    if action != "chat":
                        return self.ollama(action, **payload)
                    if isinstance(response, Exception):
                        raise response
                    return response
                with patch.object(pilot.Ollama, "call", side_effect=transport):
                    code, report = self.cli(*args)
                self.assertEqual(code, 2)
                self.assertEqual(report["evaluation_complete"], should_continue)
                self.assertEqual(report["results"][1]["status"], "PASS" if should_continue else "SKIPPED")
                self.assertEqual(report["results"][0]["metrics"]["response_issue"], issue)
                self.assertNotIn("private infrastructure", json.dumps(report))

    def test_changed_identity_prevents_resume_and_no_default_capture(self):
        self.response["outcome"] = "conflict"
        code, report = self.cli(*self.start)
        self.assertEqual(code, 2)
        rid = report["id"]
        _, private = self.cli("results", "--id", rid, "--private")
        self.assertNotIn("proposal", private["results"][0]["result"]["trace"])
        self.response["outcome"] = "answer"
        self.digest = "different"
        code, resumed = self.cli("resume", "--id", rid)
        self.assertEqual((code, resumed["results"][0]["reasons"]), (2, ["model_mismatch"]))
        self.assertEqual(self.calls, 1)
        # The most recent failed attempt has no writer trace. Earlier
        # attempts must still prevent rebinding the tag by removing the file.
        marker = self.root / rid / "writer.json"
        marker.unlink()
        self.assertEqual(self.cli("resume", "--id", rid), (2, {"error": "configuration"}))
        self.assertEqual(self.calls, 1)

    def test_writer_marker_must_match_all_records_even_on_noop_resume(self):
        code, report = self.cli(*self.start)
        self.assertEqual(code, 0)
        rid = report["id"]
        folder = self.root / rid
        marker = folder / "writer.json"
        original = marker.read_bytes()
        for bad in (None, b"{", b"null", b'""', b"[]", json.dumps("a" * 64).encode()):
            with self.subTest(marker=bad):
                if bad is None:
                    marker.unlink()
                else:
                    marker.write_bytes(bad)
                self.assertEqual(self.cli("resume", "--id", rid), (2, {"error": "configuration"}))
        marker.write_bytes(original)
        case = folder / "case-000000.json"
        saved = case.read_bytes()
        changed = json.loads(saved)
        changed["result"]["trace"]["writer_digest"] = "a" * 64
        pilot.save(case, changed)
        self.assertEqual(self.cli("resume", "--id", rid), (2, {"error": "configuration"}))
        case.write_bytes(saved)
        self.assertEqual(self.cli("resume", "--id", rid)[0], 0)
        self.assertEqual(self.calls, 1)
        # An application-only answer has no installed tag dependency.
        code, report = self.cli(*self.start[:-1], "R04")
        self.assertEqual(code, 0)
        self.assertFalse((self.root / report["id"] / "writer.json").exists())
        self.assertEqual(self.cli("resume", "--id", report["id"])[0], 0)
        self.assertEqual(self.calls, 1)

    def test_fatal_integrity_failure_even_on_completed_malformed_response(self):
        self.response["outcome"] = "unknown"
        send = reader_trial.direct(self.root, pilot.Ollama(), "assist")
        bad = send(reader_trial.inputs(reader_cases.cases()["R01"]))
        for mutate, reason in (
            (lambda r: r["retrieval"].update(query_calls=1), "non_reader_call"),
            (lambda r: r["edition"].update(revision=3), "edition"),
            (lambda r: r["retrieval"].update(generation_calls=2), "writer_calls"),
            (lambda r: r["trace"].update(snapshot=""), "contract"),
        ):
            altered = deepcopy(bad)
            mutate(altered)
            with self.subTest(reason=reason), patch.object(pilot, "operation", return_value=lambda _: altered):
                code, report = self.cli(*self.start, self.proceed, "--case", "R04")
                self.assertEqual((code, report["outcomes"]), (2, {"ERROR": 1, "SKIPPED": 1}))
                self.assertIn(reason, report["results"][0]["reasons"])
        changed = deepcopy(bad)
        changed["trace"]["snapshot"] = "different"
        rows = iter((bad, changed))
        with patch.object(pilot, "operation", return_value=lambda _: next(rows)):
            code, report = self.cli(*self.start, self.proceed, "--repeat", "3")
        self.assertEqual((code, report["outcomes"]), (2, {"ERROR": 2, "SKIPPED": 1}))
        self.assertEqual(report["results"][1]["reasons"], ["changed_snapshot"])

    def test_utf8_private_round_trip_and_sanitized_report(self):
        sample = "干燥布料 · ±0.4 mg 20 °C 2–5 → [1]\n  1. 按下记录键。\x1b]52;clipboard\x07"
        self.response = dict(outcome="answer", claims=[dict(key="s2", text=sample)])
        code, report = self.cli(*self.start[:-1], "R03", "--capture-proposals")
        self.assertEqual(code, 0, report)
        folder = self.root / report["id"]
        args = ("results", "--id", folder.name, "--utf8-report")
        _, saved = self.cli(*args, "--private", text=True)
        self.assertEqual(saved, {"saved": "private.json", "id": folder.name})
        encoded = (folder / "private.json").read_text("utf-8")
        self.assertIn("干燥布料 · ±0.4 mg 20 °C 2–5 → [1]", encoded)
        self.assertNotRegex(encoded, "[\x1b\x07]")
        detail = json.loads(encoded)["results"][0]["result"]
        self.assertEqual(detail["trace"]["proposal"]["claims"][0]["text"], sample)
        self.assertEqual(detail["answer"].count("  2. 按下记录键。"), 2)
        for as_text, name in ((True, "summary.txt"), (False, "summary.json")):
            _, saved = self.cli(*args, text=as_text)
            self.assertEqual(saved["saved"], name)
            summary = (folder / name).read_text("utf-8")
            self.assertNotRegex(summary, "干燥|clipboard|\\x1b|original_html|never store")
            self.assertIn("PASS", summary)
        with redirect_stderr(StringIO()):
            for args in (("--workspace", "18775", "--view", "assist"), ("--ollama", "--view", "source")):
                with self.assertRaises(SystemExit):
                    self.cli("start", "--suite", "reader", "--capture-proposals", *args)

    def test_reason_codes_are_closed(self):
        data = dict.fromkeys(pilot.READER_CODES, "untrusted")
        data.update(path="reader", relevance="rejected", relevance_reason="insufficient_attribute_support",
                    rejection_reasons={"malformed_claim": 1, "untrusted": 3})
        output = pilot.safe_metrics(data)
        self.assertNotIn("untrusted", json.dumps(output))
        self.assertEqual(output["relevance_reason"], "insufficient_attribute_support")
        self.assertEqual(output["rejection_reasons"], {"malformed_claim": 1})
