"""Temporary hosted probes for CI result handling using fictional fixtures."""
from argparse import ArgumentParser
import json
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase, skip
from unittest.mock import patch
from zipfile import ZipFile

import run_acceptance as acceptance
import run_ci
from test_browser import BrowserTest


class SyntheticCases(TestCase):
    def test_clean(self):
        self.assertEqual("fictional article".split(), ["fictional", "article"])

    def test_second_clean(self):
        self.assertTrue("fixture".islower())

    def test_failure(self):
        self.fail("Intentional fictional assertion failure")

    @skip("Fictional optional case omitted")
    def test_ordinary_skip(self):
        pass

    @skip("Install the fictional converter prerequisite")
    def test_prerequisite_skip(self):
        pass


def coordinator(output, regression_methods, acceptance_methods, expected_exit):
    full = lambda: [SyntheticCases(name) for name in (*regression_methods, *acceptance_methods)]
    selected = lambda: [SyntheticCases(name) for name in acceptance_methods]
    plan = run_ci.make_plan
    groups = []

    def launch(argv, **_):
        group = argv[-1]
        groups.append(group)
        return SimpleNamespace(returncode=run_ci.worker(Path(argv[-3]), group))

    with patch.object(run_ci, "regression_cases", full), patch.object(
        acceptance, "acceptance_cases", selected
    ), patch.object(
        run_ci, "make_plan", lambda regression, required: plan(regression, required, required[:1])
    ), patch.object(run_ci, "subprocess", SimpleNamespace(run=launch)):
        assert run_ci.run(output) == expected_exit

    assert groups == list(run_ci.GROUPS)
    regression = run_ci.read_json(output / "regression/report.json")
    folder = output / "acceptance"
    report = run_ci.read_json(folder / "report.json")
    bundle, = folder.glob("*.zip")
    with ZipFile(bundle) as archive:
        assert archive.testzip() is None
        assert json.loads(archive.read("report.json")) == report
        assert archive.read("report.md") == (folder / "report.md").read_bytes()
    assert regression["started"] == dict.fromkeys(regression["expected"], 1)
    assert not regression["issues"] and not regression["scope_issues"]
    assert regression["summary"]["passed"] == (expected_exit == 0)
    assert report["summary"]["automated_accepted"] == (expected_exit == 0)
    return {
        "exit": expected_exit,
        "groups_completed": len(groups),
        "case_outcomes": regression["summary"]["outcomes"],
        "acceptance_outcomes": report["summary"]["automated_counts"],
        "valid_zip": True,
    }


def browser_failure(output):
    name = "test_insert_preview_and_save_mermaid_and_uploaded_svg"
    original = getattr(BrowserTest, name)

    def fail_after_real_checks(self):
        original(self)
        self.fail("Intentional fictional failure after diagram preview and save")

    with patch.object(BrowserTest, name, fail_after_real_checks):
        data, passed = run_ci.execute_acceptance(output, [BrowserTest(name)])
    assert not passed and data["cases"][0]["status"] == "FAIL"
    folder = output / "acceptance"
    report = run_ci.read_json(folder / "report.json")
    row, = report["automated"]
    assert row["status"] == "FAIL" and row["category"] == "check"
    paths = {Path(file).name: file for file in row["artifacts"]}
    required = {"failure.log", "failure.png", "browser-diagnostics.jsonl", "final.png"}
    assert required <= paths.keys(), paths
    assert "Intentional fictional failure" in (folder / paths["failure.log"]).read_text(encoding="utf-8")
    events = [json.loads(line) for line in (folder / paths["browser-diagnostics.jsonl"]).read_text(encoding="utf-8").splitlines()]
    assert any(event.get("ready") for event in events if event["stage"] == "preview.preview.state")
    assert any("renderer.mermaid.process-start" in event.get("detail", "") for event in events)
    assert any(event["stage"] == "capture-finished" for event in events)
    bundle = acceptance.archive_report(folder, report)
    with ZipFile(bundle) as archive:
        assert archive.testzip() is None
        assert set(paths.values()) <= set(archive.namelist())
    return {"status": row["status"], "screenshot": True, "traceback": True,
            "structured_browser_diagnostics": True, "valid_zip": True}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    output = parser.parse_args().output.resolve()
    if output.is_relative_to(run_ci.ROOT) or run_ci.ROOT.is_relative_to(output):
        parser.error("Choose a fresh output directory outside the source tree.")
    output.mkdir(parents=True)
    clean = coordinator(output / "allowed-skip", ["test_ordinary_skip"],
                        ["test_clean", "test_second_clean"], 0)
    assert clean["case_outcomes"] == {"SKIP": 1, "PASS": 2}
    assert clean["acceptance_outcomes"] == {"PASS": 2}
    negative = coordinator(output / "required-nonpass", ["test_failure"],
                           ["test_prerequisite_skip", "test_ordinary_skip", "test_clean"], 1)
    assert negative["case_outcomes"] == {"FAIL": 1, "SKIP": 2, "PASS": 1}
    assert negative["acceptance_outcomes"] == {"BLOCKED": 1, "SKIP": 1, "PASS": 1}
    proof = {"allowed_regression_skip": clean, "required_fail_skip_and_blocked": negative,
             "expected_browser_failure": browser_failure(output / "browser-failure")}
    acceptance.write_json(output / "probe-verification.json", proof)
    print("CI_TRIAL_PROBE " + json.dumps(proof, sort_keys=True), flush=True)


if __name__ == "__main__":
    main()
