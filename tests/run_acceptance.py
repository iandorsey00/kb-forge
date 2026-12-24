"""Run and record isolated KB Forge acceptance checks.

Use an output directory outside the Git checkout. See docs/acceptance-v0.18-rc3.md.
"""
from argparse import ArgumentParser
from collections import Counter
from contextlib import ExitStack, contextmanager
from datetime import datetime, timezone
from functools import partial
from hashlib import sha256
from importlib.metadata import PackageNotFoundError, version
import json
import os
from pathlib import Path
import platform
import re
import secrets
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
import traceback
from urllib.parse import urlsplit
from urllib.request import urlopen
import unittest
import webbrowser
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from kbforge import release_version
from kbforge.app import Handler
from kbforge.backup import backup_collections
from kbforge.collection_manager import CollectionWorkspaces
from kbforge.diagrams import DiagramUnavailable, chrome_path, diagram_prefix, node_path
from kbforge.history import snapshot
from kbforge.renumber import id_operation
from kbforge.repository import Repository, load_article, record_article_edit, save_article, write_json
from kbforge.site_release import publish_site
if not os.environ.get("KBFORGE_CHROME"):
    try:
        if browser := chrome_path():
            os.environ["KBFORGE_CHROME"] = browser
    except DiagramUnavailable:
        pass

from test_browser import BrowserTest
from test_collection_manager import CollectionManagerTest
from test_governance import GovernanceTest
from test_import_lifecycle import ImportLifecycleTest
from test_inventory_migration import InventoryMigrationTest
from test_migration_sources import MigrationSourcesTest
from test_revision_proposals import RevisionProposalTest
from test_site_release import SiteReleaseTest
from test_source_catalog import SourceCatalogTest
from test_source_profiles import SourceProfilesTest
from test_spreadsheet_import import SpreadsheetImportTest, SpreadsheetPagesTest
from test_transfer import TransferTest
from test_supervisor import SupervisorTest, assisted_update_fixture

BROWSER_CHECKS = (
    "test_original_pdf_viewer_zoom_pan_and_download",
    "test_revision_preview_related_chips_and_translation",
    "test_insert_preview_and_save_mermaid_and_uploaded_svg",
    "test_import_preview_confirmation_and_trash_recovery",
    "test_import_mode_recommendation_override_and_stale_browser_plan",
    "test_import_workspace_refuses_an_intervening_edit",
    "test_markdown_revision_proposal_round_trip",
    "test_destructive_actions_and_checkboxes_keep_their_labels",
    "test_owner_selection_replacement_and_required_value",
    "test_catalog_persists_filters_sort_view_and_resets",
    "test_large_catalog_layout_and_columns",
    "test_governance_dashboard_review_bulk_history_and_publication",
    "test_review_deadline_editor_and_bulk_retry",
    "test_theme_applies_to_workspace_catalog_and_publication",
    "test_long_workspace_title_keeps_search_in_header_row",
    "test_editor_revision_panel_retains_unsaved_details",
    "test_graphical_acceptance_workflow",
    "test_graphical_auto_log_follows_without_displacing_the_reader",
    "test_graphical_collection_manager_keeps_workspaces_separate",
    "test_supervised_update_reconnects_to_the_same_collection_page",
    "test_download_recovery_copy_after_update_with_full_browser_storage",
    "test_recovery_download_offered_when_a_newer_revision_blocks_save",
)

WALKTHROUGHS = (
    ("collections", "Find your way around the collection", "/catalog",
     "Find New article and Import article under Create. Open Settings, then open the collection manager and select the other fictional collection in a second tab.",
     "The navigation makes common tasks easy to find. The tab and header identify each collection, and its folder is available from Settings."),
    ("settings", "Preview settings and recovery", "/collection-settings",
     "Preview a change to the suggested review interval. Go to Settings → Restore a collection from a backup. Browse for the prepared ZIP, choose its parent folder, and preview the new collection folder. Stop at the previews.",
     "The settings preview shows the previous and proposed values. The restore preview explains where KB Forge will create the new folder."),
    ("update", "Rehearse an update", "/catalog",
     "Prepare the update rehearsal and open it in a separate window. From the catalog, follow Settings → Updates and confirm the fictional release. Wait for the tab to reconnect to the catalog.",
     "You can tell what you are confirming, when the workspace is ready again, and which version is running."),
    ("revision-proposals", "Review and resume a Markdown revision batch", "/catalog",
     "1. Select both language editions of FIELD-000001 and the English edition of FIELD-000002. Choose Export selected Markdown.\n"
     "2. Extract the ZIP and add a short fictional sentence to each Markdown body. Keep the front matter and filenames. Compress the enclosing folder with manifest.json and the markdown folder inside.\n"
     "3. Open Revision proposals and upload the edited ZIP to the saved batch. Inspect both diffs for FIELD-000001 and approve that article. Reject FIELD-000002.\n"
     "4. Pause the task, stop the runner, and start it again with the same report directory. Reopen the batch from Revision proposals.\n"
     "5. Confirm the saved decisions. Apply the approved article and check Revision history for each updated edition.",
     "The two language diffs are easy to review together. The decisions survive a restart, and only the approved editions acquire a new revision."),
    ("revision-conflict", "Resolve a revision proposal conflict", "/revision-proposals",
     "1. Choose Export all editions and check that markdown/FIELD-000004/en-US.md is included. Add a short fictional sentence to the English Markdown bodies for FIELD-000001 and FIELD-000002. Repack the ZIP and upload it to the new batch.\n"
     "2. Approve both articles. In another tab, use the Catalog and editor to save a different sentence to FIELD-000001.\n"
     "3. Return to the batch and choose Apply 2 approved articles. Open the flagged proposal and choose Mark as pending review. Go back to the batch and apply the remaining approved article.",
     "The first apply identifies FIELD-000001 and leaves both proposals unapplied. After you remove its approval, FIELD-000002 receives a revision and the intervening edit to FIELD-000001 is preserved."),
)

def command_version(name, *args):
    try:
        return subprocess.check_output([name, *args], cwd=ROOT, stderr=subprocess.DEVNULL, encoding="utf-8", errors="replace",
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
    dependencies = dict.fromkeys(("mermaid", "puppeteer-core", "@fontsource/noto-sans-sc"), "unavailable")
    try:
        modules, node = diagram_prefix() / "node_modules", node_path()
    except DiagramUnavailable:
        modules, node = None, None
    if modules:
        for package in dependencies:
            try:
                manifest = json.loads((modules / package / "package.json").read_text(encoding="utf-8"))
                dependencies[package] = manifest["version"]
            except (OSError, ValueError, KeyError):
                pass
    candidate = release_version()
    return {"candidate": candidate, "platform": platform.system(), "platform_release": platform.release(), "architecture": platform.machine(),
            "python": platform.python_version(), "commit": command_version("git", "rev-parse", "HEAD"),
            "application": command_version("git", "describe", "--tags", "--always", "--dirty"),
            "pandoc": command_version("pandoc", "--version"), "node": command_version(node, "--version") if node else "unavailable",
            "diagram_packages": dependencies, "python_packages": packages,
            "browser_configured": bool(os.environ.get("KBFORGE_CHROME")),
            "fixture": "fictional bilingual example, plus a large synthetic catalog",
            "listener": "loopback / ephemeral port", "viewports": ["1200×900", "420×860"]}


def now():
    return datetime.now(timezone.utc).isoformat()


def fingerprint(files):
    digest = sha256()
    for path in sorted(files):
        digest.update(path.relative_to(ROOT).as_posix().encode("utf-8"))
        digest.update(sha256(path.read_bytes()).digest())
    return digest.hexdigest()


@contextmanager
def report_session(output):
    output.mkdir(parents=True, exist_ok=True)
    path = output / ".runner.lock"
    if path.is_symlink():
        raise ValueError("Choose a report directory without a symbolic session lock.")
    with path.open("a+b") as stream:
        try:
            if os.name == "nt":
                from msvcrt import LK_NBLCK, locking

                locking(stream.fileno(), LK_NBLCK, 1)
            else:
                from fcntl import LOCK_EX, LOCK_NB, flock

                flock(stream.fileno(), LOCK_EX | LOCK_NB)
        except OSError as error:
            raise ValueError("Another acceptance runner is using this report directory.") from error
        yield


def load_report(output):
    if output.is_relative_to(ROOT) or ROOT.is_relative_to(output):
        raise ValueError("Use a dedicated report directory outside the Git checkout.")
    config = configuration()
    fixture = fingerprint(path for path in (ROOT / "example").rglob("*") if path.is_file())
    source = fingerprint(path for folder in (ROOT / "kbforge", ROOT / "tests")
                         for path in folder.rglob("*") if path.is_file()
                         and path.suffix in (".py", ".js", ".css", ".html"))
    identity = {"candidate": config["candidate"], "commit": config["commit"], "source": source, "fixture": fixture}
    state = output / "report.json"
    output.mkdir(parents=True, exist_ok=True)
    if state.exists():
        report = json.loads(state.read_text(encoding="utf-8"))
        if report.get("schema") != 2 or report.get("identity") != identity:
            raise ValueError("This report belongs to different source or fixtures. Choose a new output directory.")
        return report
    if any(path.name != ".runner.lock" for path in output.iterdir()):
        raise ValueError("Choose an empty report directory to prepare isolated fixtures.")
    report = {"schema": 2, "identity": identity, "fixture_id": secrets.token_hex(16),
              "expected": {"automated": [test.id() for test in acceptance_cases()],
                           "assisted": [row[0] for row in WALKTHROUGHS]},
              "created": now(), "configuration": config, "automated": [], "assisted": [], "history": []}
    save_report(output, report)
    return report


def record_result(report, group, row, *, supersede=True):
    key = "name" if group == "automated" else "id"
    existing = next((item for item in report[group] if item[key] == row[key]), None)
    if existing:
        if supersede:
            report["history"].append({"group": group, "at": now(), "result": existing})
        report[group].remove(existing)
    report[group].append(row)


def save_report(output, report):
    expected = report["expected"]
    automated = {row["name"]: row["status"] for row in report["automated"]}
    assisted = {row["id"]: row["status"] for row in report["assisted"]}
    automatic_status = [automated.get(key) or "PENDING" for key in expected["automated"]]
    assisted_status = [assisted.get(key) or "PENDING" for key in expected["assisted"]]
    summary = report["summary"] = {
        "automated_accepted": all(status == "PASS" for status in automatic_status),
        "assisted_accepted": all(status in ("PASS", "SKIP") for status in assisted_status),
        "automated_counts": dict(Counter(automatic_status)),
        "assisted_counts": dict(Counter(assisted_status)),
    }
    summary["acceptance_complete"] = summary["automated_accepted"] and summary["assisted_accepted"]
    write_json(output / "report.json", report)
    header = ["# KB Forge acceptance report", "",
              "All acceptance checks completed and accepted." if summary["acceptance_complete"] else "Acceptance needs review.",
              "", "## Environment", ""]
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
    if report.get("history"):
        header += ["", "## Superseded results", ""]
        for item in report["history"]:
            record = item["result"]
            header += [f"- {item['at']} · {record['name']} · {record.get('status') or 'Draft'}",
                       record.get("feedback", ""), *(f"  - [{asset}]({asset})" for asset in record.get("artifacts", []))]
    if report.get("extra_artifacts"):
        header += ["", "## Diagnostic logs", ""]
        header += [f"- [{name}]({name})" for name in report["extra_artifacts"]]
    tmp = output / ".report.md.tmp"
    tmp.write_text("\n".join(header) + "\n", encoding="utf-8")
    tmp.replace(output / "report.md")


def report_files(output, report):
    names = {"report.md", "report.json", *report.get("extra_artifacts", [])}
    for result in (*report["automated"], *report["assisted"], *(item["result"] for item in report.get("history", []))):
        names.update(result.get("artifacts", []))
    for name in sorted(names):
        relative = Path(name)
        if name not in ("report.md", "report.json", "assisted-workspace.log") and relative.parts[:1] != ("artifacts",):
            continue
        path = output / relative
        if path.resolve().is_relative_to(output) and path.is_file() and not path.is_symlink():
            yield path


def write_report_zip(output, report, kind, files):
    from tempfile import NamedTemporaryFile

    config = report["configuration"]
    candidate = re.sub(r"[^a-zA-Z0-9.-]", "-", config["candidate"]) or "unversioned"
    system = re.sub(r"[^a-z0-9-]", "-", config["platform"].lower())
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%SZ")
    prefix = f"kb-forge-{candidate}-{kind}-{system}-{timestamp}-"
    with NamedTemporaryFile(dir=output, prefix=prefix, suffix=".zip", delete=False) as stream:
        target = Path(stream.name)
    try:
        with ZipFile(target, "w", compression=ZIP_DEFLATED) as bundle:
            for path in files:
                if path.resolve().is_relative_to(output) and path.is_file() and not path.is_symlink():
                    bundle.write(path, path.relative_to(output).as_posix())
    except BaseException:
        target.unlink(missing_ok=True)
        raise
    return target


def archive_report(output, report):
    return write_report_zip(output, report, "acceptance", report_files(output, report))


def archive_results(output, report):
    """Include both reports and their diagnostics when opened from a consolidated run."""
    root = output.parent
    regression = root / "regression" / "report.json"
    if output.name != "acceptance" or not regression.is_file() or regression.resolve() != regression:
        return archive_report(output, report)
    if json.loads(regression.read_text(encoding="utf-8"))["identity"] != report["identity"]:
        raise ValueError("The acceptance and regression reports describe different candidates.")
    files = [*report_files(output, report), regression, regression.with_name("report.md"),
             root / "inventory.json", root / "automated-console.log"]
    files.extend(sorted(regression.parent.glob("*/browser-diagnostics.jsonl")))
    return write_report_zip(root, report, "verification", files)


class AcceptanceResult(unittest.TextTestResult):
    def __init__(self, stream, descriptions, verbosity, output, report, *, started=None, recorded=None):
        super().__init__(stream, descriptions, verbosity)
        self.output, self.report = output, report
        self.outcomes = {}
        self.started, self.recorded = started, recorded

    def startTest(self, test):
        super().startTest(test)
        folder = self.output / "artifacts" / test.id().split(".")[-1]
        if folder.exists():
            folder = folder.with_name(folder.name + "-" + secrets.token_hex(4))
        folder.mkdir(parents=True)
        test.artifact_dir = folder
        if self.started:
            self.started(test.id())

    def addSuccess(self, test):
        super().addSuccess(test)
        self.outcomes[test] = "PASS", "", ""

    def addSkip(self, test, reason):
        super().addSkip(test, reason)
        missing = "Install" in reason or "install" in reason or "Set KBFORGE" in reason
        self.outcomes[test] = ("BLOCKED" if missing else "SKIP"), reason, "prerequisite" if missing else ""

    def _failure(self, test, err, *, category="check"):
        detail = "".join(traceback.format_exception(*err))
        (test.artifact_dir / "failure.log").write_text(detail, encoding="utf-8")
        self.outcomes[test] = "FAIL", str(err[1]), category
        if isinstance(test, BrowserTest) and hasattr(test, "socket"):
            test.capture_artifact("failure")

    def addFailure(self, test, err):
        super().addFailure(test, err)
        self._failure(test, err)

    def addError(self, test, err):
        super().addError(test, err)
        setting_up = any(frame.name in ("_callSetUp", "_callTearDown", "_callCleanup")
                         for frame in traceback.extract_tb(err[2]))
        self._failure(test, err, category="infrastructure" if setting_up else "execution")

    def addSubTest(self, test, subtest, err):
        super().addSubTest(test, subtest, err)
        if err is not None:
            self._failure(test, err)

    def stopTest(self, test):
        super().stopTest(test)
        status, feedback, category = self.outcomes.pop(test, ("FAIL", "The test did not report a result.", "infrastructure"))
        files = sorted(path.relative_to(self.output).as_posix() for path in test.artifact_dir.iterdir() if path.is_file())
        row = {"name": test.id(), "status": status, "feedback": feedback, "category": category, "artifacts": files}
        if self.recorded:
            if self.recorded(row):
                self.stop()
        else:
            record_result(self.report, "automated", row)
            save_report(self.output, self.report)


def acceptance_cases():
    loader = unittest.TestLoader()
    return [test for case in (ImportLifecycleTest, InventoryMigrationTest, SourceCatalogTest, SourceProfilesTest, TransferTest,
                              MigrationSourcesTest, SpreadsheetImportTest, SpreadsheetPagesTest,
                              RevisionProposalTest, GovernanceTest, SiteReleaseTest,
                              CollectionManagerTest, SupervisorTest)
            for test in loader.loadTestsFromTestCase(case)] + [BrowserTest(name) for name in BROWSER_CHECKS]


def automate(output, report, *, cases=None, started=None, recorded=None, stream=None):
    suite = unittest.TestSuite(acceptance_cases() if cases is None else cases)
    runner = unittest.TextTestRunner(stream=stream, verbosity=2, resultclass=partial(
        AcceptanceResult, output=output, report=report, started=started, recorded=recorded))
    return runner.run(suite).wasSuccessful()


def prepare_assisted_collection(output, report):
    fixture = output / "fixture"
    marker = fixture / "fixture.json"
    if fixture.exists():
        if fixture.is_symlink() or marker.is_symlink() or json.loads(marker.read_text(encoding="utf-8"))["id"] != report["fixture_id"]:
            raise ValueError("The prepared fixture does not belong to this report.")
        if any(path.is_symlink() for path in fixture.rglob("*")):
            raise ValueError("Prepared fixtures cannot contain symbolic links.")
        repo = Repository(fixture / "collection")
        CollectionWorkspaces(Handler, scope=fixture).check_output_paths(repo)
        return repo, fixture / "fictional-collection-backup.zip"
    with TemporaryDirectory(prefix=".fixture-", dir=output) as temporary:
        staged = Path(temporary) / "fixture"
        collection = staged / "collection"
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
        backup_collections(collection, staged / "fictional-collection-backup.zip", record=False)
        write_json(staged / "fixture.json", {"id": report["fixture_id"]})
        staged.rename(fixture)
    return Repository(fixture / "collection"), fixture / "fictional-collection-backup.zip"


@contextmanager
def assisted_workspace(output, report, *, frame_origin=""):
    if frame_origin:
        origin = urlsplit(frame_origin)
        if origin.hostname != "127.0.0.1" or not origin.port or frame_origin != f"http://127.0.0.1:{origin.port}":
            raise ValueError("The acceptance workspace can only be embedded by its loopback runner.")
    repo, package = prepare_assisted_collection(output, report)
    if package.is_symlink() or package.resolve() != package or not package.is_file():
        raise ValueError("The prepared fictional collection backup is unavailable.")
    class LoggedHandler(Handler):
        def frame_ancestors(self):
            return frame_origin or super().frame_ancestors()

        def log_message(self, format, *args):
            with (output / "assisted-workspace.log").open("a", encoding="utf-8") as log:
                log.write(format % args + "\n")

        def updates(self, _):
            self.send_error(405, "Application updates are disabled in the acceptance workspace.")

        def apply_update(self, _):
            self.send_error(405, "Application updates are disabled in the acceptance workspace.")

    manager = CollectionWorkspaces(LoggedHandler, scope=output / "fixture")
    sibling = output / "fixture" / "second-collection"
    if not sibling.exists():
        from kbforge.repository import initialize_collection

        initialize_collection(sibling, "Fictional second collection", "DEMO", 5, "en-US")
    try:
        manager.open(str(sibling))
        manager.remember(repo)
        with manager.bind(repo, 0) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                base = f"http://127.0.0.1:{server.server_port}"
                with urlopen(base + "/health", timeout=5) as response:
                    if response.status != 200:
                        raise RuntimeError("The assisted workspace failed its health check.")
                yield base, package
            finally:
                server.shutdown()
                thread.join()
    finally:
        manager.close()


@contextmanager
def update_rehearsal(output):
    if not shutil.which("git"):
        raise ValueError("Install Git to prepare the isolated update rehearsal.")
    with assisted_update_fixture(output) as (fixture, _, _):
        yield fixture.base


def assisted(output, report, open_browser):
    try:
        with ExitStack() as lifetime:
            base, package = lifetime.enter_context(assisted_workspace(output, report))
            print("Use these short tasks to judge visual quality and ease of use. Mark a task and move on once you have an impression.")
            print(f"Fictional collection backup: {package}")
            finished = {item["id"] for item in report["assisted"] if item.get("status")}
            for key, name, route, instructions, expected in WALKTHROUGHS:
                if key in finished:
                    continue
                try:
                    workspace = lifetime.enter_context(update_rehearsal(output)) if key == "update" else base
                except (OSError, ValueError, AssertionError) as error:
                    print(f"Update rehearsal unavailable: {error}")
                    workspace = ""
                print(f"\n{name}\n{workspace + route if workspace else output}\n{instructions}\nExpected: {expected}")
                if open_browser and workspace:
                    webbrowser.open(workspace + route)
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
                        destination = output / "artifacts" / f"assisted-{key}-{secrets.token_hex(8)}{source.suffix.lower()}"
                        destination.parent.mkdir(exist_ok=True)
                        shutil.copyfile(source, destination)
                        artifacts.append(destination.relative_to(output).as_posix())
                    else:
                        print("Screenshot attachment skipped. Select a PNG, JPEG or WebP file up to 16 MiB.")
                if (output / "assisted-workspace.log").is_file():
                    artifacts.append("assisted-workspace.log")
                record_result(report, "assisted", {"id": key, "name": name, "status": labels[choice], "feedback": feedback,
                                                            "artifacts": artifacts, "expected": expected, "instructions": instructions})
                save_report(output, report)
    except (EOFError, KeyboardInterrupt):
        print("\nPaused. Run the same command again to continue.")


def main(argv=None):
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="Report directory outside the repository.")
    parser.add_argument("--mode", choices=("auto", "assisted", "both"), default="auto")
    parser.add_argument("--gui", action="store_true", help="Open the local graphical runner.")
    parser.add_argument("--open-browser", action="store_true", help="Open each assisted task in the default browser.")
    args = parser.parse_args(argv)
    if args.output is None and not args.gui:
        parser.error("Supply an output directory outside the checkout.")
    candidate = re.sub(r"[^a-zA-Z0-9.-]", "-", release_version())
    output = (args.output or ROOT.parent / f"kb-forge-{candidate}-acceptance").resolve()
    if output.is_relative_to(ROOT) or ROOT.is_relative_to(output):
        parser.error("Use a dedicated report directory outside the Git checkout.")
    try:
        with report_session(output):
            return run(output, args)
    except (OSError, ValueError) as error:
        parser.error(str(error))


def run(output, args):
    report = load_report(output)
    if args.gui:
        from acceptance_gui import run_gui

        return run_gui(output, report, args.mode)
    success = True
    if args.mode in ("auto", "both"):
        report["configuration"] = configuration()
        success = automate(output, report)
        success = success and all(row["status"] == "PASS" for row in report["automated"])
    if args.mode in ("assisted", "both"):
        assisted(output, report, args.open_browser)
    save_report(output, report)
    package = archive_report(output, report)
    print(f"Acceptance reports: {output / 'report.md'}, {output / 'report.json'} and {package}")
    return int(not success)


if __name__ == "__main__":
    sys.modules["run_acceptance"] = sys.modules[__name__]
    raise SystemExit(main())
