"""Local workspace instances and the per-user list of recent collections."""

from contextlib import suppress
from functools import partial
from ipaddress import ip_address
from pathlib import Path
import os
import secrets
import subprocess
import sys
from threading import RLock, Thread
from time import monotonic

from .article_changes import require_clean
from .backup import backup_schedule
from .local_settings import user_config_directory
from .network import AddressHTTPServer
from .repository import Repository, initialize_collection, read_mapping, write_json

LOOPBACK = ip_address("127.0.0.1")
SOURCE = Path(__file__).resolve().parent.parent


def local_recent_path():
    if override := os.environ.get("KBFORGE_RECENT_COLLECTIONS"):
        return Path(override).expanduser()
    return user_config_directory() / "recent-collections.json"


def absolute_path(value):
    path = Path(value.strip()).expanduser()
    if not path.is_absolute():
        raise ValueError("Enter a full path on the computer running KB Forge.")
    return path


def outside_checkout(path):
    path = path.resolve()
    if path.is_relative_to(SOURCE):
        raise ValueError("Choose a location outside the KB Forge application directory.")
    return path


def open_directory(root):
    if sys.platform == "win32":
        os.startfile(str(root))
    else:
        program = "open" if sys.platform == "darwin" else "xdg-open"
        subprocess.run([program, str(root)], check=True, timeout=10,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


class CollectionWorkspaces:
    """Each listening address permanently identifies one collection for its lifetime."""

    def __init__(self, handler, *, scope=None):
        self.handler = handler
        self.scope = Path(scope).resolve() if scope else None
        self.write_lock = RLock()
        self.update_lock = RLock()
        self.servers = {}
        self.workers = []
        self.restart_required = False
        self.update_available = False
        self.closing = False
        self.memory_recent = []
        self.drafts = {}
        self.supervisor = None

    def bind(self, repo, port):
        if repo:
            self.scoped(repo.root)
            self.check_output_paths(repo)
        server = AddressHTTPServer(LOOPBACK, port, partial(self.handler, repo, secrets.token_hex(32)))
        server.collection_manager = self
        server.write_lock, server.update_lock = self.write_lock, self.update_lock
        root = repo.root if repo else None
        server.collection_root = root
        self.servers[root] = server
        return server

    def start_collection(self, repo, port):
        server = self.bind(repo, port)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.workers.append((server, thread))

    def scoped(self, path):
        path = path.resolve()
        if self.scope and not path.is_relative_to(self.scope):
            raise ValueError("Choose a path inside the isolated acceptance fixture.")
        return path

    def check_output_paths(self, repo):
        if not self.scope:
            return
        if schedule := backup_schedule(repo):
            self.scoped(schedule[0])
        for raw in repo.config.get("publication_destinations", {}).values():
            self.scoped(repo.root / Path(raw).expanduser())

    def addresses(self):
        return [{"root": str(root) if root else None, "port": server.server_port}
                for root, server in self.servers.items()]

    def draft_activity(self, root, identifier, dirty):
        key = (root, identifier)
        now = monotonic()
        self.drafts = {name: until for name, until in self.drafts.items() if until > now}
        if dirty:
            if key in self.drafts or len(self.drafts) < 500:
                self.drafts[key] = now + 100
        else:
            self.drafts.pop(key, None)

    def pending_work(self):
        now = monotonic()
        if any(until > now for until in self.drafts.values()):
            return "An editor has unsaved work. Save the open draft before updating."
        if any(session.sources and session.until > now for server in self.servers.values()
               for session in getattr(server, "import_sessions", {}).values()):
            return "An article import is staged. Finish or cancel it before updating."
        from .document_batches import DocumentBatch

        profile = self.scope / ".docx-staging" if self.scope else None
        if any(DocumentBatch(root, profile).converting() for root in self.servers if root):
            return "A document conversion is running. Wait for it to finish or cancel it before updating."
        return ""

    def recent(self):
        if self.scope:
            return self.memory_recent
        try:
            path = outside_checkout(local_recent_path())
            rows = read_mapping(path.read_text(encoding="utf-8")).get("collections", [])
            return [row for row in rows if isinstance(row, dict) and isinstance(row.get("path"), str)
                    and isinstance(row.get("name"), str)][:12]
        except (OSError, RuntimeError, ValueError, TypeError):
            return self.memory_recent

    def last_collection(self):
        entries = self.recent()
        if entries:
            try:
                repo = Repository(self.scoped(absolute_path(entries[0]["path"])))
                require_clean(repo.path("registry"))
                backup_schedule(repo)
                return repo
            except (OSError, RuntimeError, ValueError):
                pass
        return None

    def remember(self, repo):
        rows = [row for row in self.recent() if os.path.normcase(row["path"]) != os.path.normcase(str(repo.root))]
        name = repo.config.get("workspace", {}).get("name") or repo.config["branding"]["name"]
        self.memory_recent = [{"name": name, "path": str(repo.root)}, *rows][:12]
        if self.scope:
            return
        try:
            path = outside_checkout(local_recent_path())
            path.parent.mkdir(parents=True, exist_ok=True)
            write_json(path, {"collections": self.memory_recent})
        except (OSError, RuntimeError, ValueError):
            # Preferences can remain in memory on hosts with no writable profile.
            pass

    def create(self, path, name, prefix, digits, language):
        with self.write_lock:
            if self.restart_required or self.closing:
                raise ValueError("Reopen KB Forge before creating a collection.")
            requested = absolute_path(path)
            if requested.exists() or requested.is_symlink():
                raise ValueError("Choose a location that does not already exist.")
            destination = self.scoped(outside_checkout(requested))
            if any((parent / "kbforge.yaml").is_file() for parent in destination.parents):
                raise ValueError("Choose a new location outside existing collections.")
            try:
                initialize_collection(destination, name, prefix, digits, language)
            except FileExistsError:
                raise ValueError("Choose a location that does not already exist.") from None
            return self.open(str(destination))

    def open(self, value):
        with self.write_lock:
            if self.restart_required or self.closing:
                raise ValueError("Restart KB Forge before opening a collection.")
            repo = Repository(self.scoped(absolute_path(value)))
            require_clean(repo.path("registry"))
            backup_schedule(repo)
            if repo.root not in self.servers:
                self.start_collection(repo, 0)
            self.remember(repo)
            return f"http://{LOOPBACK}:{self.servers[repo.root].server_port}/"

    def mark_restart(self, required=True):
        self.restart_required = required
        for server in self.servers.values():
            server.restart_required = required

    def close(self):
        with self.write_lock:
            self.closing = True
            workers = tuple(self.workers)
        for server, thread in workers:
            server.shutdown()
            thread.join()
            server.server_close()
