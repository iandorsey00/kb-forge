"""Run the regression inventory once and produce both CI reports."""
from argparse import ArgumentParser
from collections import Counter
from functools import partial
import json
import os
from pathlib import Path
import subprocess
import sys
from time import perf_counter
import unittest
from zipfile import ZipFile

import run_acceptance as acceptance

ROOT = acceptance.ROOT
COLD_BROWSER_CHECKS = (
    "test_browser.BrowserTest.test_governance_dashboard_review_bulk_history_and_publication",
    "test_browser.BrowserTest.test_insert_preview_and_save_mermaid_and_uploaded_svg",
)
GROUPS = ("regression-only", "cold-browser", "acceptance")
REGRESSION_OK = {"PASS", "SKIP", "EXPECTED_FAILURE"}


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def cases_in(suite):
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from cases_in(item)
        else:
            yield item


def regression_cases():
    loader = unittest.TestLoader()
    tests = list(cases_in(loader.discover(str(ROOT / "tests"))))
    if loader.errors:
        raise ValueError("Regression discovery failed.\n" + "\n".join(loader.errors))
    return tests


def make_plan(regression, selected, cold=COLD_BROWSER_CHECKS):
    for label, names in (("regression", regression), ("acceptance", selected), ("cold browser", cold)):
        if not names or len(names) != len(set(names)):
            raise ValueError(f"The {label} inventory must include unique test names.")
    if missing := set(selected) - set(regression):
        raise ValueError(f"Acceptance cases missing from regression discovery: {sorted(missing)}")
    if missing := set(cold) - set(selected):
        raise ValueError(f"Cold browser probes missing from acceptance: {sorted(missing)}")
    return {"expected": regression, "acceptance": selected, "groups": {
        "regression-only": [name for name in regression if name not in selected],
        "cold-browser": list(cold),
        "acceptance": [name for name in selected if name not in cold],
    }}


class RegressionResult(unittest.TextTestResult):
    """Keep unittest console diagnostics and record a structured outcome per case."""

    def __init__(self, *args):
        super().__init__(*args)
        self.started = []
        self.outcomes = {}
        self.scope_issues = []

    def startTest(self, test):
        self.started.append(test.id())
        super().startTest(test)

    def record(self, test, status):
        if test.id() in self.started:
            current = self.outcomes.get(test.id())
            if current != "ERROR" and (current not in {"FAIL", "SKIP"} or status in {"ERROR", "FAIL"}):
                self.outcomes[test.id()] = status
        else:
            self.scope_issues.append({"scope": test.id(), "status": status})

    def addSuccess(self, test):
        super().addSuccess(test)
        self.record(test, "PASS")

    def addSkip(self, test, reason):
        super().addSkip(test, reason)
        self.record(getattr(test, "test_case", test), "SKIP")

    def addFailure(self, test, err):
        super().addFailure(test, err)
        self.record(test, "FAIL")

    def addError(self, test, err):
        super().addError(test, err)
        self.record(test, "ERROR")

    def addSubTest(self, test, subtest, err):
        super().addSubTest(test, subtest, err)
        if err:
            self.record(test, "FAIL" if issubclass(err[0], test.failureException) else "ERROR")

    def addExpectedFailure(self, test, err):
        super().addExpectedFailure(test, err)
        self.record(test, "EXPECTED_FAILURE")

    def addUnexpectedSuccess(self, test):
        super().addUnexpectedSuccess(test)
        self.record(test, "UNEXPECTED_SUCCESS")


class CiAcceptanceResult(acceptance.AcceptanceResult):
    """Preserve existing case artifacts and handle suite-level unittest events."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.scope_issues = []
        self.active = None

    def startTest(self, test):
        self.active = test
        super().startTest(test)

    def stopTest(self, test):
        super().stopTest(test)
        self.active = None

    def addError(self, test, err):
        if test is self.active:
            super().addError(test, err)
        else:
            unittest.TextTestResult.addError(self, test, err)
            self.scope_issues.append({"scope": test.id(), "status": "ERROR"})

    def addSkip(self, test, reason):
        if test is self.active:
            super().addSkip(test, reason)
        else:
            unittest.TextTestResult.addSkip(self, test, reason)
            if self.active is not None and self.active is getattr(test, "test_case", None):
                if self.outcomes.get(self.active, ("", "", ""))[0] != "FAIL":
                    self.outcomes[self.active] = "SKIP", reason, ""
            else:
                self.scope_issues.append({"scope": test.id(), "status": "SKIP"})

    def addExpectedFailure(self, test, err):
        super().addExpectedFailure(test, err)
        self.outcomes[test] = "SKIP", str(err[1]), "expected-failure"

    def addUnexpectedSuccess(self, test):
        super().addUnexpectedSuccess(test)
        self.outcomes[test] = "FAIL", "An expected failure unexpectedly passed.", "unexpected-success"


def regression_status(row):
    category, status = row.get("category"), row["status"]
    if category == "expected-failure":
        return "EXPECTED_FAILURE"
    if category == "unexpected-success":
        return "UNEXPECTED_SUCCESS"
    if status == "FAIL" and category in ("execution", "infrastructure"):
        return "ERROR"
    return "SKIP" if status == "BLOCKED" else status


def execute_regression(output, cases):
    os.environ["KBFORGE_BROWSER_EVIDENCE"] = str(output / "regression")
    result = unittest.TextTestRunner(verbosity=2, resultclass=RegressionResult).run(unittest.TestSuite(cases))
    return {"started": result.started, "scope_issues": result.scope_issues,
            "cases": [{"name": name, "status": status} for name, status in result.outcomes.items()]}, result.wasSuccessful()


def execute_acceptance(output, cases):
    started, rows = [], []
    folder = output / "acceptance"
    with acceptance.report_session(folder):
        report = acceptance.load_report(folder)

        def record(row):
            rows.append(row)
            acceptance.record_result(report, "automated", row)
            acceptance.save_report(folder, report)

        result = unittest.TextTestRunner(verbosity=2, resultclass=partial(
            CiAcceptanceResult, output=folder, report=report, started=started.append, recorded=record,
        )).run(unittest.TestSuite(cases))
    return {"started": started, "scope_issues": result.scope_issues,
            "cases": [{"name": row["name"], "status": regression_status(row)} for row in rows]}, result.wasSuccessful()


def worker(output, group):
    plan = read_json(output / "inventory.json")
    expected = plan["groups"][group]
    cases = regression_cases() if group == "regression-only" else acceptance.acceptance_cases()
    by_name = {test.id(): test for test in cases}
    if missing := set(expected) - set(by_name):
        raise ValueError(f"{group} cannot load planned test cases: {sorted(missing)}")
    execute = execute_regression if group == "regression-only" else execute_acceptance
    result, passed = execute(output, [by_name[name] for name in expected])
    acceptance.write_json(output / f"{group}.json", result)
    return int(not passed)


def combine(plan, workers):
    expected = plan["expected"]
    started = Counter(name for group in workers for name in group["started"])
    rows = [row for group in workers for row in group["cases"]]
    reported = Counter(row["name"] for row in rows)
    by_name = {row["name"]: row["status"] for row in rows}
    issues = []
    for group in workers:
        if group["started"] != plan["groups"][group["group"]]:
            issues.append(f"{group['group']} did not start exactly its assigned cases in plan order.")
    if started != Counter(expected) or reported != Counter(expected):
        issues.append("Started and reported case inventories must both match discovery exactly once.")
    problems = [issue for group in workers for issue in group["scope_issues"]]
    cases = [{"name": name, "status": by_name.get(name, "NOT RUN")} for name in expected]
    passed = not (issues or any(j["exit"] for j in workers) or any(
        issue["status"] != "SKIP" for issue in problems
    ) or any(row["status"] not in REGRESSION_OK for row in cases))
    return {"expected": expected, "cases": cases, "started": dict(started), "issues": issues,
            "scope_issues": problems, "summary": {"passed": passed, "outcomes": dict(Counter(
                row["status"] for row in cases))},
            "groups": [{key: job[key] for key in ("group", "exit", "seconds")} for job in workers]}


def write_regression(output, report):
    dest = output / "regression"
    dest.mkdir(exist_ok=True)
    acceptance.write_json(dest / "report.json", report)
    step = "PASS" if report["summary"]["passed"] else "FAIL"
    lines = ["# KB Forge regression report", "", f"Result **{step}**", "",
             f"Expected cases {len(report['expected'])}", ""]
    lines.extend(f"- **{row['status']}** {row['name']}" for row in report["cases"])
    lines.extend(["", "## Coverage and suite issues", ""])
    lines.extend(f"- {issue}" for issue in report["issues"])
    lines.extend(f"- **{issue['status']}** {issue['scope']}" for issue in report["scope_issues"])
    lines.append("")
    (dest / "report.md").write_text("\n".join(lines), encoding="utf-8")


def verify_acceptance_package(folder, bundle, report, expected):
    rows = report["automated"]
    if (Counter(row["name"] for row in rows) != Counter(expected)
            or report["expected"]["automated"] != expected):
        raise ValueError("Acceptance results must match the planned case inventory exactly once.")
    with ZipFile(bundle) as archive:
        if archive.testzip() is not None:
            raise ValueError("The acceptance evidence ZIP failed its integrity check.")
        if json.loads(archive.read("report.json")) != report or archive.read("report.md") != (folder / "report.md").read_bytes():
            raise ValueError("The acceptance evidence ZIP does not contain the current reports.")
        expected_entries = {"report.json", "report.md", *(name for row in rows for name in row["artifacts"])}
        if set(archive.namelist()) != expected_entries or len(archive.namelist()) != len(expected_entries):
            raise ValueError("The acceptance evidence ZIP does not match the case attachments.")
    return all(row["status"] == "PASS" for row in rows)


def run_workers(output, plan):
    workers = []
    with (output / "automated-console.log").open("w", encoding="utf-8") as log:
        for group in GROUPS:
            label = f"## {group} ({len(plan['groups'][group])} cases)"
            print(label, flush=True)
            log.write(label + "\n")
            started = perf_counter()
            with subprocess.Popen([sys.executable, "-B", __file__, "--output", str(output), "--worker", group],
                                  cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                  encoding="utf-8", errors="replace",
                                  env={**os.environ, "PYTHONIOENCODING": "utf-8"}) as child:
                for line in child.stdout:
                    log.write(line)
                    print(line, end="", flush=True)
                status = child.wait()
            details = output / f"{group}.json"
            data = read_json(details) if details.is_file() else {"started": [], "scope_issues": [], "cases": []}
            workers.append({"group": group, "exit": status, "seconds": round(perf_counter() - started, 3), **data})
    return workers


def run(output):
    plan = make_plan([case.id() for case in regression_cases()],
                     [case.id() for case in acceptance.acceptance_cases()])
    output.mkdir(parents=True)
    acceptance.write_json(output / "inventory.json", plan)
    folder = output / "acceptance"
    with acceptance.report_session(folder):
        report = acceptance.load_report(folder)
        initial_identity = report["identity"]

    regression = combine(plan, run_workers(output, plan))
    regression["identity"] = initial_identity
    write_regression(output, regression)
    with acceptance.report_session(folder):
        report = acceptance.load_report(folder)
        if report["identity"] != initial_identity:
            raise ValueError("Acceptance report identity changed during verification.")
        acceptance.save_report(folder, report)
        package = acceptance.archive_report(folder, report)
        print(f"Acceptance evidence: {package}", flush=True)
        print(f"Combined verification evidence: {acceptance.archive_results(folder, report)}", flush=True)
        accepted = verify_acceptance_package(folder, package, report, plan["acceptance"])
    if not accepted:
        print("One or more required automated acceptance checks did not pass.", file=sys.stderr)
    if not regression["summary"]["passed"]:
        print("Regression output contains failed, missing or duplicate results.", file=sys.stderr)
    return int(not (accepted and regression["summary"]["passed"]))


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="New report directory outside the checkout.")
    parser.add_argument("--assisted", action="store_true", help="Open the graphical runner after the automated checks.")
    parser.add_argument("--worker", choices=GROUPS, help="Internal verification subprocess.")
    args = parser.parse_args()
    output = args.output.resolve()
    if output.is_relative_to(ROOT) or ROOT.is_relative_to(output):
        parser.error("Choose a report directory outside the checkout.")
    try:
        if args.worker:
            return worker(output, args.worker)
        sys.stdout.reconfigure(errors="backslashreplace")
        status = run(output)
        if args.assisted:
            assisted_status = acceptance.main(["--mode", "assisted", "--gui", "--output", str(output / "acceptance")])
            return status or assisted_status
        return status
    except (OSError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    raise SystemExit(main())
