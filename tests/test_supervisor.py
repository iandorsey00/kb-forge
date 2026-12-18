"""Run confirmed updates and rollback against disposable Git releases over loopback."""

from base64 import urlsafe_b64encode
from contextlib import ExitStack, contextmanager, suppress
from pathlib import Path
import json
import os
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic, sleep
import unittest
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from kbforge.local_settings import native_io_path
from kbforge.repository import Repository, initialize_collection
from kbforge.update import git
from test_import_lifecycle import markdown

PROJECT = Path(__file__).resolve().parents[1]
COMMIT = ("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit")


def token(html):
    return re.search(r'name="_token" value="([a-f0-9]+)"', html)[1]


def request(base, path, fields=None, *, expected=200):
    data = urlencode(fields).encode("utf-8") if fields is not None else None
    req = Request(base + path, data=data, headers={"Origin": base} if data is not None else {})
    try:
        response = urlopen(req, timeout=5)
    except HTTPError as error:
        response = error
    with response:
        assert response.status == expected, response.status
        return response.read().decode("utf-8")


class SupervisedFixture:
    def __init__(self, root):
        self.root = root.resolve()
        self.upstream = self.root / "upstream"
        self.checkout = self.root / "checkout"
        self.profile = self.root / "profile"
        self.temp = self.root / "scratch"
        self.temp.mkdir()
        self.log = self.root / "launcher.log"
        self.stack = ExitStack()
        shutil.copytree(PROJECT / "kbforge", self.upstream / "kbforge",
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        (self.upstream / "CHANGELOG.md").write_text("## v1.0.0\n", encoding="utf-8")
        git(self.upstream, "init", "-b", "main")
        git(self.upstream, "add", ".")
        git(self.upstream, *COMMIT, "-m", "Initial fictional release")
        git(self.upstream, "tag", "v1.0.0")
        git(self.root, "clone", str(self.upstream), str(self.checkout))
        self.before = git(self.checkout, "rev-parse", "HEAD")
        self.first, self.second = self.root / "collection-1", self.root / "collection-2"
        for location, name in ((self.first, "Fictional first"), (self.second, "Fictional second")):
            initialize_collection(location, name, "KB", 5, "en-US")
            Repository(location).create({"title": name, "owner": "Synthetic team", "type": "article", "language": "en-US"})

    def release(self, *, broken=False, version="v1.1.0"):
        (self.upstream / "CHANGELOG.md").write_text(f"## {version}\n", encoding="utf-8")
        if broken:
            (self.upstream / "kbforge" / "__main__.py").write_text("raise SystemExit(4)\n", encoding="utf-8")
        git(self.upstream, *COMMIT, "-am", "Fictional replacement")
        git(self.upstream, "tag", version)
        return git(self.upstream, "rev-parse", "HEAD")

    def start(self):
        stream = self.stack.enter_context(self.log.open("wb"))
        env = {**os.environ, "KBFORGE_SUPERVISOR_HOME": str(self.profile),
               "KBFORGE_COLLECTION_SCOPE": str(self.root),
               "KBFORGE_RECENT_COLLECTIONS": str(self.root / "recent.json"),
               "TMPDIR": str(self.temp), "TEMP": str(self.temp), "TMP": str(self.temp),
               "PYTHONDONTWRITEBYTECODE": "1"}
        self.process = subprocess.Popen([sys.executable, "-B", "-m", "kbforge", "--supervised",
                                         str(self.first), "--port", "0"], cwd=self.checkout, env=env,
                                        stdin=subprocess.DEVNULL, stdout=stream, stderr=subprocess.STDOUT)

        def ready():
            match = re.search(r"KB Forge is running at (http://127\.0\.0\.1:\d+)",
                              self.log.read_text(encoding="utf-8", errors="replace"))
            if match:
                with urlopen(match[1] + "/health", timeout=3) as response:
                    if response.read() == b"KB Forge workspace\n":
                        return match[1]
            return None

        self.base = self.wait(ready, "launcher startup")
        return self.base

    def wait(self, condition, description, timeout=65):
        deadline = monotonic() + timeout
        while monotonic() < deadline:
            if self.process.poll() is not None:
                break
            with suppress(OSError):
                if value := condition():
                    return value
            sleep(.2)
        raise AssertionError(f"Timed out waiting for {description}. {self.log.read_text(encoding='utf-8', errors='replace')[-1800:]}")

    def open_second(self):
        html = request(self.base, "/collections")
        opened = request(self.base, "/collections", {"_token": token(html), "path": str(self.second), "action": "open"})
        return re.search(r'href="(http://127\.0\.0\.1:\d+)/" data-open-collection', opened)[1]

    def updates(self, target, return_to="/catalog"):
        html = request(self.base, "/updates")
        return {"_token": token(html), "action": "install", "target": target, "confirm": "yes", "return_to": return_to}

    def outcome(self, page):
        ticket = re.search(r'data-restart-ticket="([a-f0-9]+)"', page)[1]

        def result():
            row = json.loads(request(self.base, "/restart-status?ticket=" + ticket))
            return row if row["status"] != "waiting" else None

        return self.wait(result, "verified restart outcome")

    def close(self):
        if getattr(self, "process", None) and self.process.poll() is None:
            for launch in self.temp.glob("kbforge-session-*/launch.json"):
                with suppress(OSError, ValueError):
                    generation = json.loads(launch.read_text(encoding="utf-8"))["generation"]
                    (launch.parent / f"stop-{generation}").touch()
            try:
                self.process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                self.process.terminate()
                self.process.wait(timeout=10)
        self.stack.close()


@contextmanager
def assisted_update_fixture(output):
    """Use the graphical rehearsal's checkout and state layout under a long report path."""
    # Git can write long ref paths even on Windows hosts where ordinary Python
    # paths cannot enumerate them during cleanup.
    with TemporaryDirectory(prefix=".update-rehearsal-", dir=native_io_path(output)) as temporary:
        # Git for Windows needs the conventional path when it launches a helper.
        root = output / Path(temporary).name
        # Match a Windows acceptance output nested below a user profile. Keep
        # individual components short and include spaces without shell quoting.
        nested = root / "Windows rehearsal with spaces"
        while len(os.fsencode(nested)) < 146:
            nested /= "Fictional acceptance output"
        nested.mkdir(parents=True)
        fixture = SupervisedFixture(nested)
        try:
            fixture.start()
            second = fixture.open_second()
            target = fixture.release()
            yield fixture, second, target
        finally:
            fixture.close()


@unittest.skipUnless(shutil.which("git") and shutil.which("pandoc"), "Install Git and Pandoc.")
class SupervisorTest(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.fixture = SupervisedFixture(root)
        self.addCleanup(self.fixture.close)
        self.base = self.fixture.start()

    def test_verified_update_keeps_addresses_and_rejects_old_forms(self):
        second = self.fixture.open_second()
        editor = "/edit?id=KB-00001&language=en-US"
        old_second = token(request(second, editor))
        target = self.fixture.release()
        lease = {"_token": old_second, "draft": "a" * 32, "dirty": "yes"}
        request(second, "/editor-activity", lease)
        held = request(self.base, "/updates", self.fixture.updates(target))
        self.assertIn("An editor has unsaved work", held)
        request(second, "/editor-activity", {**lease, "dirty": "no"})
        staged = request(second, "/import", {"_token": old_second, "filename": "fictional.md",
                                              "file_data": urlsafe_b64encode(markdown(metadata={"type": "article"})).decode("ascii")})
        stage = re.search(r'name="stage" value="([A-Za-z0-9_-]+)"', staged)[1]
        self.assertIn("An article import is staged", request(self.base, "/updates", self.fixture.updates(target)))
        request(second, "/import", {"_token": old_second, "stage": stage, "action": "cancel"})
        page = request(self.base, "/updates", self.fixture.updates(target))
        self.assertIn('data-return="/catalog"', page)
        outcome = self.fixture.outcome(page)
        self.assertEqual((outcome["status"], outcome["version"]), ("ready", "v1.1.0"))
        self.assertIn("KB Forge v1.1.0", request(second, "/collections"))
        self.assertIn("Fictional second", request(second, editor))
        self.assertIn("Fictional first", request(self.base, editor))
        self.assertIn("Forbidden", request(second, editor, {"_token": old_second, "body": "Ignore old token"}, expected=403))
        new_second = token(request(second, editor))
        self.assertIn("Forbidden", request(self.base, editor, {"_token": new_second, "body": "Ignore other collection"}, expected=403))
        self.assertEqual(git(self.fixture.checkout, "rev-parse", "HEAD"), self.fixture.before)
        self.assertEqual([row[1]["title"] for row in Repository(self.fixture.second).scan()], ["Fictional second"])

    def test_failed_replacement_restarts_the_previous_application(self):
        second = self.fixture.open_second()
        target = self.fixture.release(broken=True)
        outcome = self.fixture.outcome(request(self.base, "/updates", self.fixture.updates(target)))
        self.assertEqual(outcome["status"], "restored")
        self.assertNotIn("is installed", outcome["message"])
        self.assertIn("KB Forge v1.0.0", request(self.base, "/collections"))
        self.assertIn("Fictional second", request(second, "/"))
        self.assertFalse(list(self.fixture.profile.glob("*/installed.json")))
