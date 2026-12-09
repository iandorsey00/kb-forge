"""Run and record isolated KB Forge acceptance checks.

Use an output directory outside the Git checkout. See docs/acceptance-v0.17-rc2.md.
"""
from argparse import ArgumentParser
from datetime import datetime, timezone
from functools import partial
from importlib.metadata import PackageNotFoundError, version
from ipaddress import ip_address
import json
import os
from pathlib import Path
import platform
import secrets
import shutil
import subprocess
import sys
from threading import Lock, Thread
import traceback
from urllib.request import urlopen
import unittest
import webbrowser
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from kbforge.app import Handler
from kbforge.history import snapshot
from kbforge.network import AddressHTTPServer
from kbforge.renumber import id_operation
from kbforge.repository import Repository, load_article, record_article_edit, save_article, write_json
from kbforge.site_release import publish_site
from test_browser import BrowserTest
from test_governance import GovernanceTest
from test_import_lifecycle import ImportLifecycleTest
from test_site_release import SiteReleaseTest

BROWSER_CHECKS = (
    "test_revision_preview_related_chips_and_translation",
    "test_insert_preview_and_save_mermaid_and_uploaded_svg",
    "test_import_preview_confirmation_and_trash_recovery",
    "test_import_mode_recommendation_override_and_stale_browser_plan",
    "test_import_workspace_refuses_an_intervening_edit",
    "test_destructive_actions_and_checkboxes_keep_their_labels",
    "test_owner_selection_replacement_and_required_value",
    "test_catalog_persists_filters_sort_view_and_resets",
    "test_large_catalog_layout_and_columns",
    "test_governance_dashboard_review_bulk_history_and_publication",
    "test_review_deadline_editor_and_bulk_retry",
    "test_theme_applies_to_workspace_catalog_and_publication",
    "test_long_workspace_title_keeps_search_in_header_row",
)
WALKTHROUGHS = (
    ("dashboard", "Scan the dashboard", "/",
     "Glance at the desktop dashboard, then narrow the window. Which item draws your eye first?",
     "The header, search and most urgent work are easy to find without horizontal scrolling."),
    ("catalog", "Scan article results", "/catalog",
     "Find the display guide in Browse. Tab to a control you would use next. Try Table or Maintenance if it helps.",
     "Titles and languages are easy to scan. Keyboard focus and the purpose of each view are clear."),
    ("author", "Find the editor’s key controls", "/edit?id=FIELD-000001&language=en-US",
     "Skim the editor as if you were about to update instructions. Look for Preview, the revision note and Save. Leave the article as it is.",
     "Those controls are easy to spot. Settings and metadata leave enough room for the article."),
    ("import", "Understand an import proposal", "/import",
     "Open the prepared fictional ZIP. See how quickly you can tell which article it would update and why. Leave the proposal unconfirmed.",
     "The recommendation, evidence and confirmation are distinct, and there is little reading or scrolling before the decision."),
    ("bulk", "Orient in a bulk edit", "/bulk?edition=FIELD-000001%2Fen-US&edition=FIELD-000002%2Fen-US",
     "Look at the preselected editions. Pick a metadata field and judge how clear its controls feel. Leave the edit unapplied.",
     "The affected editions, applicable operations and next step are clear at a glance."),
    ("release", "Find the active release and rollback", "/publications",
     "Find the active release and Preview rollback for an older prepared release. See if you can predict what it would change.",
     "The active release and row actions are easy to distinguish. The rollback preview explains its scope."),
)


def command_version(name, *args):
    try:
        return subprocess.check_output([name, *args], cwd=ROOT, stderr=subprocess.DEVNULL, text=True,
                                       timeout=8).strip().splitlines()[0]
    except (OSError, subprocess.SubprocessError, IndexError):
        return "unavailable"


def configuration():
    packages = {}
    for package in ("websocket-client", "reportlab", "pypdf", "fonttools", "PyYAML", "psutil"):
        try:
            packages[package] = version(package)
        except PackageNotFoundError:
            packages[package] = "unavailable"
    diagram_dir = Path(os.environ.get("KBFORGE_DIAGRAM_DEPS") or ROOT)
    try:
        dependencies = json.loads((diagram_dir / "package.json").read_text(encoding="utf-8")).get("dependencies", {})
    except (OSError, ValueError):
        dependencies = {}
    candidate = next((line.split()[1] for line in (ROOT / "CHANGELOG.md").read_text(encoding="utf-8").splitlines()
                      if line.startswith("## v") and "candidate" in line), "")
    return {"candidate": candidate, "platform": platform.system(), "platform_release": platform.release(), "architecture": platform.machine(),
            "python": platform.python_version(), "application": command_version("git", "describe", "--tags", "--always", "--dirty"),
            "pandoc": command_version("pandoc", "--version"), "node": command_version("node", "--version"),
            "diagram_packages": dependencies, "python_packages": packages,
            "browser_configured": bool(os.environ.get("KBFORGE_CHROME")),
            "fixture": "fictional bilingual example, plus a large synthetic catalog",
            "listener": "loopback / ephemeral port", "viewports": ["1200×900", "420×860"]}


def save_report(output, report):
    write_json(output / "report.json", report)
    header = ["# KB Forge acceptance report", "", "## Environment", ""]
    header += [f"- **{key}** {json.dumps(value, ensure_ascii=False)}" for key, value in report["configuration"].items()]
    for key, title in (("automated", "Automated functional acceptance"), ("assisted", "Assisted usability acceptance")):
        header += ["", f"## {title}", ""]
        if not report[key]:
            header.append("Pending.")
        for result in report[key]:
            header += [f"### {result['status']} · {result['name']}", "", result.get("feedback", "")]
            for attachment in result.get("artifacts", []):
                header.append(f"- [{attachment}]({attachment})")
            if result.get("expected"):
                header.append("Expected: " + result["expected"])
            if result.get("instructions"):
                header.append("Task: " + result["instructions"])
    tmp = output / ".report.md.tmp"
    tmp.write_text("\n".join(header) + "\n", encoding="utf-8")
    tmp.replace(output / "report.md")


def archive_report(output, report):
    from tempfile import NamedTemporaryFile

    names = {"report.md", "report.json"}
    for result in (*report["automated"], *report["assisted"]):
        names.update(result.get("artifacts", []))
    with NamedTemporaryFile(dir=output, prefix=".report-", suffix=".zip", delete=False) as stream:
        staged = Path(stream.name)
    try:
        with ZipFile(staged, "w", compression=ZIP_DEFLATED) as bundle:
            for name in sorted(names):
                relative = Path(name)
                if name not in ("report.md", "report.json", "assisted-workspace.log") and relative.parts[:1] != ("artifacts",):
                    continue
                path = output / relative
                if path.resolve().is_relative_to(output) and path.is_file() and not path.is_symlink():
                    bundle.write(path, relative.as_posix())
        staged.replace(output / "report.zip")
    finally:
        staged.unlink(missing_ok=True)


class AcceptanceResult(unittest.TextTestResult):
    def __init__(self, stream, descriptions, verbosity, output, report):
        super().__init__(stream, descriptions, verbosity)
        self.output, self.report = output, report
        self.outcomes = {}

    def startTest(self, test):
        super().startTest(test)
        folder = self.output / "artifacts" / test.id().split(".")[-1]
        folder.mkdir(parents=True, exist_ok=True)
        test.artifact_dir = folder

    def addSuccess(self, test):
        super().addSuccess(test)
        self.outcomes[test] = "PASS", ""

    def addSkip(self, test, reason):
        super().addSkip(test, reason)
        self.outcomes[test] = "SKIP", reason

    def _failure(self, test, err):
        detail = "".join(traceback.format_exception(*err))
        (test.artifact_dir / "failure.log").write_text(detail, encoding="utf-8")
        self.outcomes[test] = "FAIL", str(err[1])
        if isinstance(test, BrowserTest) and hasattr(test, "socket"):
            test.capture_artifact("failure")

    def addFailure(self, test, err):
        super().addFailure(test, err)
        self._failure(test, err)

    def addError(self, test, err):
        super().addError(test, err)
        self._failure(test, err)

    def addSubTest(self, test, subtest, err):
        super().addSubTest(test, subtest, err)
        if err is not None:
            self._failure(test, err)

    def stopTest(self, test):
        super().stopTest(test)
        status, feedback = self.outcomes.get(test, ("FAIL", "The test did not report a result."))
        files = sorted(str(path.relative_to(self.output).as_posix()) for path in test.artifact_dir.iterdir() if path.is_file())
        self.report["automated"].append({"name": test.id(), "status": status, "feedback": feedback, "artifacts": files})
        save_report(self.output, self.report)


def automate(output, report):
    report["automated"] = []
    loader = unittest.TestLoader()
    suite = unittest.TestSuite([*(loader.loadTestsFromTestCase(case) for case in
                                 (ImportLifecycleTest, GovernanceTest, SiteReleaseTest)),
                                *(BrowserTest(name) for name in BROWSER_CHECKS)])
    runner = unittest.TextTestRunner(verbosity=2, resultclass=partial(AcceptanceResult, output=output, report=report))
    return runner.run(suite).wasSuccessful()


def prepare_assisted_collection(output):
    collection = output / "assisted-collection"
    if collection.exists():
        return Repository(collection)
    shutil.copytree(ROOT / "example", collection)
    repo = Repository(collection)
    repo.config["workspace"] = {"name": "Northshore Field Services Knowledge Base"}
    repo.config["publication_destinations"] = {"example": "../assisted-site"}
    write_json(collection / "kbforge.yaml", repo.config)
    publish_site(repo, "example", include_pdfs=False, apply=True)
    article_id = "FIELD-000001"
    path = repo.article_path(article_id, "en-US")
    metadata, body = load_article(path)
    with id_operation(repo), snapshot(repo, article_id, "Clarified the last inspection step"):
        record_article_edit(metadata, body)
        save_article(path, metadata, body + "\nRecord the result in the service log.\n", raw_body=True)
    publish_site(repo, "example", include_pdfs=False, include_api=True, apply=True)
    return repo


def assisted(output, report, open_browser):
    repo = prepare_assisted_collection(output)
    package = output / "fictional-display.zip"
    if not package.exists():
        with ZipFile(package, "w") as archive:
            origin = ROOT / "example" / "articles" / "FIELD-000001"
            for path in sorted(origin.rglob("*")):
                if path.is_file():
                    archive.write(path, path.relative_to(origin).as_posix())
    class LoggedHandler(Handler):
        def log_message(self, format, *args):
            with (output / "assisted-workspace.log").open("a", encoding="utf-8") as log:
                log.write(format % args + "\n")

    with AddressHTTPServer(ip_address("127.0.0.1"), 0, partial(LoggedHandler, repo, secrets.token_hex(32))) as server:
        server.write_lock, server.update_lock = Lock(), Lock()
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            base = f"http://127.0.0.1:{server.server_port}"
            with urlopen(base + "/health", timeout=5) as response:
                if response.status != 200:
                    raise RuntimeError("The assisted workspace failed its health check.")
            print("Use these short tasks to judge visual quality and ease of use. Mark a task and move on once you have an impression.")
            print(f"Fictional import package: {package}")
            finished = {item["id"] for item in report["assisted"]}
            for key, name, route, instructions, expected in WALKTHROUGHS:
                if key in finished:
                    continue
                print(f"\n{name}\n{base + route}\n{instructions}\nExpected: {expected}")
                if open_browser:
                    webbrowser.open(base + route)
                labels = {"p": "PASS", "f": "FAIL", "s": "SKIP", "n": "NEEDS IMPROVEMENT"}
                choice = ""
                while choice not in labels:
                    choice = input("[P]ass, [F]ail, [S]kip, [N]eeds improvement, [Q] pause: ").strip().lower()
                    if choice == "q":
                        print("Paused. Run the same command again to continue.")
                        return
                feedback = input("Feedback (optional): ").strip()
                attachment = input("Path to a fictional-workspace screenshot (optional): ").strip().strip('"')
                artifacts = []
                if attachment:
                    source = Path(attachment).expanduser()
                    if source.is_file() and source.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"} and source.stat().st_size <= 16 * 1024 * 1024:
                        destination = output / "artifacts" / f"assisted-{key}{source.suffix.lower()}"
                        destination.parent.mkdir(exist_ok=True)
                        shutil.copyfile(source, destination)
                        artifacts.append(destination.relative_to(output).as_posix())
                    else:
                        print("Screenshot attachment skipped. Select a PNG, JPEG or WebP file up to 16 MiB.")
                if (output / "assisted-workspace.log").is_file():
                    artifacts.append("assisted-workspace.log")
                report["assisted"].append({"id": key, "name": name, "status": labels[choice], "feedback": feedback,
                                           "artifacts": artifacts, "expected": expected, "instructions": instructions})
                save_report(output, report)
        except (EOFError, KeyboardInterrupt):
            print("\nPaused. Run the same command again to continue.")
        finally:
            server.shutdown()
            thread.join()


def main(argv=None):
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path, help="Report directory outside the repository.")
    parser.add_argument("--mode", choices=("auto", "assisted", "both"), default="auto")
    parser.add_argument("--open-browser", action="store_true", help="Open each assisted task in the default browser.")
    args = parser.parse_args(argv)
    output = args.output.resolve()
    if output.is_relative_to(ROOT) or ROOT.is_relative_to(output):
        parser.error("Use a dedicated report directory outside the Git checkout.")
    output.mkdir(parents=True, exist_ok=True)
    state = output / "report.json"
    if state.exists():
        report = json.loads(state.read_text(encoding="utf-8"))
        if report.get("schema") != 1:
            parser.error("Use a new report directory for this version of the runner.")
    else:
        report = {"schema": 1, "created": datetime.now(timezone.utc).isoformat(),
                  "configuration": configuration(), "automated": [], "assisted": []}
    success = True
    if args.mode in ("auto", "both"):
        report["configuration"] = configuration()
        success = automate(output, report)
    if args.mode in ("assisted", "both"):
        assisted(output, report, args.open_browser)
    save_report(output, report)
    archive_report(output, report)
    print(f"Acceptance reports: {output / 'report.md'}, {output / 'report.json'} and {output / 'report.zip'}")
    return int(not success)


if __name__ == "__main__":
    raise SystemExit(main())
