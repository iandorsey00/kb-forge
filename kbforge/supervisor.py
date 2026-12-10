"""Opt-in local launcher for verified replacement and rollback of a Git installation."""

from contextlib import contextmanager
from argparse import ArgumentParser
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event, Thread
from time import monotonic, sleep, time
from urllib.request import ProxyHandler, Request, build_opener

from .collection_manager import outside_checkout
from .local_settings import user_config_directory
from .repository import read_mapping, write_json
from .update import SOURCE_ROOT, git, stable_update

HANDOFF = "KBFORGE_SUPERVISED_SESSION"
REVISION = re.compile(r"[a-f0-9]{40}|[a-f0-9]{64}")
TICKET = re.compile(r"[a-f0-9]{32}")
START_TIMEOUT = 45


def identity(root):
    return sha256(os.fsencode(os.path.normcase(root or ""))).hexdigest()


def record(path):
    try:
        return read_mapping(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None


@contextmanager
def installation_lock(path):
    with path.open("a+b") as stream:
        try:
            if os.name == "nt":
                from msvcrt import LK_NBLCK, locking

                stream.seek(0)
                locking(stream.fileno(), LK_NBLCK, 1)
            else:
                from fcntl import LOCK_EX, LOCK_NB, flock

                flock(stream.fileno(), LOCK_EX | LOCK_NB)
        except OSError as error:
            raise ValueError("Stop the other supervised KB Forge instance for this checkout first.") from error
        yield


class ChildSession:
    """The workspace side of the launcher's private, per-process handshake."""

    def __init__(self, directory, launch):
        self.directory = directory
        self.launch = launch
        self.generation = launch["generation"]
        self.source = Path(launch["source"])
        self.pending = ""
        self.proof = launch["proof"]
        self.revision = launch["revision"]

    @classmethod
    def current(cls):
        if not (path := os.environ.get(HANDOFF)):
            return None
        directory = Path(path)
        launch = record(directory / "launch.json")
        if not launch:
            raise ValueError("The launcher session is unavailable. Start KB Forge through its launcher.")
        revision = git(SOURCE_ROOT, "rev-parse", "HEAD")
        if launch.get("revision") != revision:
            raise ValueError("The workspace checkout does not match the launcher’s selected revision.")
        return cls(directory, launch)

    def enabled(self):
        return (self.directory / f"activate-{self.generation}").is_file()

    def stopping(self):
        if (self.directory / f"stop-{self.generation}").exists():
            return True
        try:
            return time() - (self.directory / "heartbeat").stat().st_mtime > 20
        except OSError:
            return True

    def ready(self, workspaces):
        write_json(self.directory / "ready.json", {"generation": self.generation, "revision": self.revision,
                                                  "workspaces": workspaces})

    def check(self, *, background=False):
        return stable_update(self.source, installed=self.revision, background=background)

    def request(self, ticket, target, workspaces):
        if self.pending or not self.enabled():
            raise ValueError("A supervised restart is already in progress.")
        write_json(self.directory / "request.json", {"generation": self.generation, "target": target,
                                                    "ticket": ticket, "workspaces": workspaces})
        self.pending = ticket

    def outcome(self, ticket):
        if not TICKET.fullmatch(ticket):
            return None
        return record(self.directory / f"outcome-{ticket}.json")


class Launcher:
    def __init__(self, source, state, control, args):
        self.source, self.state, self.control, self.args = source, state, control, args
        self.installed_file = state / "installed.json"
        self.process = None
        self.launch = None
        self.client = build_opener(ProxyHandler({}))

    def source_revision(self):
        return git(self.source, "rev-parse", "HEAD")

    def version_root(self, revision):
        if not REVISION.fullmatch(revision):
            raise ValueError("The saved application revision is invalid.")
        versions = self.state / "versions"
        versions.mkdir(exist_ok=True)
        root = versions / revision
        if not root.exists():
            git(self.source, "worktree", "add", "--detach", str(root), revision, timeout=90)
        if root.resolve() != root or git(root, "rev-parse", "HEAD") != revision:
            raise ValueError("The saved application directory does not match its verified revision.")
        if git(root, "status", "--porcelain", "--untracked-files=all"):
            raise ValueError("The saved application directory contains local edits. Restore a clean checkout to continue.")
        return root

    def shutdown(self):
        if not self.process or self.process.poll() is not None:
            return
        (self.control / f"stop-{self.launch['generation']}").touch()
        try:
            self.process.wait(timeout=20)
        except subprocess.TimeoutExpired:
            self.process.terminate()
            try:
                self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=5)

    def start(self, root, revision, workspaces=None):
        self.launch = {"generation": secrets.token_hex(16), "revision": revision, "source": str(self.source),
                       "proof": secrets.token_hex(32), "workspaces": workspaces}
        (self.control / "ready.json").unlink(missing_ok=True)
        write_json(self.control / "launch.json", self.launch)
        environment = {**os.environ, HANDOFF: str(self.control)}
        self.process = subprocess.Popen([sys.executable, "-B", "-m", "kbforge", *self.args], cwd=root, env=environment)
        deadline = monotonic() + START_TIMEOUT
        try:
            while monotonic() < deadline and self.process.poll() is None:
                ready = record(self.control / "ready.json")
                if ready and self.healthy(ready, workspaces):
                    return ready["workspaces"]
                sleep(.2)
            raise ValueError("The replacement did not pass the workspace health checks on its original addresses.")
        except BaseException:
            self.shutdown()
            raise

    def healthy(self, ready, expected):
        if (ready.get("generation") != self.launch["generation"] or ready.get("revision") != self.launch["revision"]
                or not ready.get("workspaces") or expected is not None and ready["workspaces"] != expected):
            return False
        for workspace in ready["workspaces"]:
            request = Request(f"http://127.0.0.1:{workspace['port']}/health",
                              headers={"X-KB-Supervisor": self.launch["proof"]})
            try:
                with self.client.open(request, timeout=2) as response:
                    proof = json.load(response)
            except (OSError, ValueError):
                return False
            if proof != {"generation": self.launch["generation"], "revision": self.launch["revision"],
                         "identity": identity(workspace["root"])}:
                return False
        return True

    def activate(self):
        (self.control / f"activate-{self.launch['generation']}").touch()

    def outcome(self, ticket, status, message, version=""):
        write_json(self.control / f"outcome-{ticket}.json",
                   {"status": status, "message": message, "version": version})

    def switch(self, root, revision, request):
        ticket = request["ticket"]
        workspaces = request["workspaces"]
        try:
            release = stable_update(self.source, installed=revision)
            if not release or release.target != request["target"]:
                raise ValueError("The stable release changed. Check for updates and confirm again.")
            if release.dependencies:
                raise ValueError("Dependency requirements changed. Prepare a manual upgrade using the release notes.")
            replacement = self.version_root(release.target)
            previous = self.version_root(revision)
        except (OSError, ValueError) as error:
            self.outcome(ticket, "failed", f"Update preparation failed. The current workspace is still running. {error}")
            return root, revision
        self.shutdown()
        previous_selection = record(self.installed_file)
        try:
            self.start(replacement, release.target, workspaces)
            write_json(self.installed_file, {"revision": release.target, "previous": revision, "version": release.tag})
            self.activate()
        except (OSError, ValueError) as error:
            self.shutdown()
            try:
                if previous_selection is None:
                    self.installed_file.unlink(missing_ok=True)
                else:
                    write_json(self.installed_file, previous_selection)
                self.start(previous, revision, workspaces)
                self.activate()
            except (OSError, ValueError):
                self.outcome(ticket, "failed", "The new and previous applications could not start. Stop the launcher and use the previous version from its saved checkout.")
                raise ValueError(f"Restart failed. The previous version is available at {previous}. {error}") from error
            self.outcome(ticket, "restored", "The replacement did not start. The previous version has been restarted and verified.")
            return previous, revision
        self.outcome(ticket, "ready", f"{release.tag} is installed and all open workspaces are healthy.", release.tag)
        return replacement, release.target

    def run(self, *, rollback):
        selection = record(self.installed_file) or {}
        initial = self.source_revision()
        revision = selection.get("revision", initial)
        if rollback:
            if not selection.get("previous"):
                raise ValueError("There is no previous supervised installation to restore.")
            revision = selection["previous"]
        if revision == initial and not selection and not rollback:
            root = self.source
            if git(root, "status", "--porcelain", "--untracked-files=all"):
                raise ValueError("Start the supervised launcher from a clean Git checkout.")
        else:
            root = self.version_root(revision)
        try:
            self.start(root, revision)
            self.activate()
            if rollback:
                write_json(self.installed_file, {"revision": revision, "previous": selection["revision"]})
            while self.process.poll() is None:
                path = self.control / "request.json"
                request = record(path)
                if request:
                    path.unlink()
                    if (request.get("generation") == self.launch["generation"]
                            and TICKET.fullmatch(request.get("ticket", ""))):
                        root, revision = self.switch(root, revision, request)
                sleep(.2)
            return self.process.returncode
        finally:
            self.shutdown()


def launch(args, *, rollback=False):
    try:
        override = os.environ.get("KBFORGE_SUPERVISOR_HOME")
        home = Path(override).expanduser() if override else user_config_directory() / "supervised"
        state = outside_checkout(home / identity(SOURCE_ROOT))
        state.mkdir(parents=True, exist_ok=True)
        with installation_lock(state / "launcher.lock"), TemporaryDirectory(prefix="kbforge-session-") as control:
            directory = Path(control)
            heartbeat = directory / "heartbeat"
            heartbeat.touch()
            stopped = Event()

            def keep_alive():
                while not stopped.wait(2):
                    heartbeat.touch()

            worker = Thread(target=keep_alive, daemon=True)
            worker.start()
            try:
                return Launcher(SOURCE_ROOT, state, directory, args).run(rollback=rollback)
            finally:
                stopped.set()
                worker.join()
    except KeyboardInterrupt:
        return 0
    except (OSError, ValueError, RuntimeError) as error:
        print(f"KB Forge launcher: {error}", file=sys.stderr, flush=True)
        return 1


def launcher_cli(argv, *, rollback=False):
    parser = ArgumentParser(description="Launch a local workspace with verified application restarts.")
    parser.add_argument("collection", type=Path, nargs="?")
    parser.add_argument("--collections", action="store_true", help="Open the collection manager without a collection")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args(argv)
    if args.collection and args.collections:
        parser.error("Choose a collection path or --collections.")
    if not 0 <= args.port <= 65535:
        parser.error("Use a port from 0 to 65535.")
    selection = str(args.collection.resolve()) if args.collection else "--collections"
    return launch([selection, "--port", str(args.port)], rollback=rollback)
