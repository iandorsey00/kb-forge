"""Serve only the files in a dedicated KB Forge publication."""

from functools import lru_cache
from http.server import BaseHTTPRequestHandler
from ipaddress import ip_address
import os
from pathlib import Path
import shutil
from urllib.parse import unquote, urlsplit

from .network import AddressHTTPServer, READER_HEALTH, authority, print_deployment
from .repository import LANGUAGE, TOKEN, read_mapping
from .site_api import CATALOG_PATH, api_files
from .site_release import active_release, load_release

MEDIA_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".pdf": "application/pdf",
    ".ttf": "font/ttf",
    ".txt": "text/plain; charset=utf-8",
}


def publication_files(manifest):
    """Build an allowlist of expected export paths from the manifest."""
    files = {"index.html", "style.css"}
    editions, fonts = manifest.get("editions"), manifest.get("font_assets", [])
    if manifest.get("version") != 1 or not isinstance(editions, list) or not isinstance(fonts, list):
        raise ValueError("Invalid publication manifest. Rebuild the published site.")
    for edition in editions:
        if not isinstance(edition, dict):
            raise ValueError("Invalid published edition in the manifest.")
        article_id, language = edition.get("id"), edition.get("language")
        if not (isinstance(article_id, str) and TOKEN.fullmatch(article_id)
                and isinstance(language, str) and LANGUAGE.fullmatch(language)):
            raise ValueError("Invalid published article ID or language in the manifest.")
        stem = f"articles/{article_id}/{language}"
        if edition.get("html") != f"{stem}.html" or (
            "pdf" in edition and edition["pdf"] != f"{stem}.pdf"
        ):
            raise ValueError("Invalid article path in the publication manifest.")
        files.add(f"{stem}.html")
        if "pdf" in edition:
            files.add(f"{stem}.pdf")
    for name in fonts:
        if not isinstance(name, str) or (
            name != "fonts.css" and not (
                name.startswith("fonts/") and name.count("/") == 1
                and not any(char in name for char in "\\:\0")
                and Path(name).suffix.lower() in (".ttf", ".txt")
            )
        ):
            raise ValueError("Invalid font path in the publication manifest.")
        files.add(name)
    files.update(api_files(manifest))
    return frozenset(files)


def published_file(root, name):
    path = root / name
    # The export directory is operator-controlled. Reject links and special files
    # even if the publication manifest lists their expected names.
    if path.resolve() != path or not path.is_file():
        raise FileNotFoundError(name)
    return path


class PublishedSite:
    def __init__(self, root):
        self.root = root.resolve(strict=True)
        if not self.root.is_dir() or (self.root / "kbforge.yaml").exists():
            raise ValueError("Choose a dedicated static export or managed publication directory.")
        self.static_files = None
        if (self.root / "manifest.json").exists():
            manifest = published_file(self.root, "manifest.json")
            self.static_files = publication_files(read_mapping(manifest.read_text(encoding="utf-8")))
        folder, names = self.current()
        for name in sorted(names):
            published_file(folder, name)

    @lru_cache(maxsize=4)
    def release(self, release_id):
        folder, manifest = load_release(self.root, release_id)
        return folder, publication_files(manifest)

    def current(self):
        if self.static_files is not None:
            return self.root, self.static_files
        release_id = active_release(self.root)
        if release_id is None:
            raise ValueError("No active release. Export a site or publish to this destination first.")
        return self.release(release_id)

    def file(self, name):
        folder, names = self.current()
        if name not in names:
            raise FileNotFoundError(name)
        return published_file(folder, name)


class ReaderHandler(BaseHTTPRequestHandler):
    server_version = "KB Forge"
    sys_version = ""

    def version_string(self):
        return self.server_version

    def log_message(self, format, *args):
        # Avoid storing client addresses, URL queries, or headers in service logs.
        pass

    def respond(self, status, content_type, length):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(length))
        if status == 405:
            self.send_header("Allow", "GET, HEAD")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header(
            "Content-Security-Policy",
            "frame-ancestors 'none'; object-src 'none'; base-uri 'none'; form-action 'none'",
        )
        self.end_headers()

    def reply(self, status, body):
        self.respond(status, MEDIA_TYPES[".txt"], len(body))
        if self.command != "HEAD":
            self.wfile.write(body)

    def request_origin(self, host, path):
        settings = self.server.settings
        backend_ip, port, *_ = self.connection.getsockname()
        backend = authority(ip_address(backend_ip), port)
        if self.server.public_origin and host in self.server.public_hosts:
            return self.server.public_origin
        if settings.proxy and path != "/health":
            return None
        canonical = backend.removesuffix(":80") if port == 80 else backend
        if host in (backend, canonical):
            return f"http://{canonical}"
        return None

    def dispatch(self):
        # Require origin-form request targets and a single explicit Host. Files
        # are looked up by exact allowlist key, never by client-supplied paths.
        if not self.path.startswith("/") or self.path.startswith("//") or "#" in self.path:
            self.reply(400, b"Invalid request target.\n")
            return
        path = unquote(self.path.partition("?")[0])
        hosts = self.headers.get_all("Host", [])
        origin = self.request_origin(hosts[0].lower(), path) if len(hosts) == 1 else None
        if origin is None:
            self.reply(400, b"Use a browser address printed by KB Forge.\n")
            return
        origins = self.headers.get_all("Origin", [])
        if origins and origins != [origin]:
            self.reply(403, b"Cross-origin request refused.\n")
            return
        if (path in ("/chat", "/chat.js") and os.getenv("KNOWLEDGE_PUBLISHED_KEY")
                and self.command in ("GET", "HEAD", "POST")
                and (self.server.settings.proxy or not self.headers.get_all("Authorization"))):
            from . import chat
            return chat.reader(self, path, origin)
        if self.command not in ("GET", "HEAD"):
            self.reply(405, b"This service is read-only.\n")
            return
        if not self.server.settings.proxy and self.headers.get_all("Authorization"):
            self.reply(400, b"This HTTP listener does not accept credentials.\n")
            return
        if path == "/health":
            self.reply(200, READER_HEALTH)
            return
        name = "index.html" if path == "/" else path[1:]
        try:
            chat_home = (name == "index.html" and os.getenv("KNOWLEDGE_PUBLISHED_KEY")
                         and CATALOG_PATH in self.server.site.current()[1])
            file = self.server.site.file(name)
            stream = file.open("rb")
        except FileNotFoundError:
            self.reply(404, b"Published page unavailable.\n")
            return
        except (OSError, ValueError):
            self.reply(503, b"Publication unavailable. Contact the operator.\n")
            return
        with stream:
            if chat_home:
                # Add navigation at serve time only. Static and offline copies stay unchanged.
                body = stream.read().replace(b'</header>', b'<a href="/chat">Chat</a></header>', 1)
                self.respond(200, MEDIA_TYPES[".html"], len(body))
                if self.command == "GET":
                    self.wfile.write(body)
                return
            self.respond(200, MEDIA_TYPES[file.suffix.lower()], os.fstat(stream.fileno()).st_size)
            if self.command == "GET":
                shutil.copyfileobj(stream, self.wfile)

    def do_GET(self):
        try:
            self.dispatch()
        except (ConnectionError, TimeoutError):
            pass

    do_HEAD = do_POST = do_PUT = do_DELETE = do_PATCH = do_OPTIONS = do_GET


class ReaderServer(AddressHTTPServer):
    def __init__(self, settings, site):
        self.settings = settings
        self.site = site
        self.public_origin = settings.base_url
        self.public_hosts = set()
        if self.public_origin:
            url = urlsplit(self.public_origin)
            self.public_hosts.add(url.netloc)
            if url.port is None:
                self.public_hosts.add(f"{url.netloc}:{443 if url.scheme == 'https' else 80}")
        super().__init__(settings.ip, settings.port, ReaderHandler)

    def get_request(self):
        connection, address = super().get_request()
        connection.settimeout(10)
        return connection, address


def serve(path, settings, interfaces):
    site = PublishedSite(path)
    try:
        server = ReaderServer(settings, site)
    except OSError as error:
        raise ValueError(
            f"Could not listen on {authority(settings.ip, settings.port)}: {error}. "
            "Run network status to check the address. If the port is in use, choose another with --port."
        ) from error
    with server:
        print("KB Forge published reader")
        print_deployment(settings, interfaces, listening=True)
        print("Status: Listening. Test remote connectivity from a second device.", flush=True)
        server.serve_forever()
    return 0
