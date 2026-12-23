"""Loopback service for graphical KB Forge acceptance. It only serves synthetic fixtures."""
from contextlib import ExitStack, suppress
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
import secrets
import shutil
import subprocess
from tempfile import TemporaryDirectory
from threading import RLock, Thread
from urllib.parse import parse_qs, urlsplit
import webbrowser

from kbforge.diagrams import DiagramUnavailable, chrome_path
from kbforge.svg import RASTER_TYPES
from run_acceptance import (WALKTHROUGHS, acceptance_cases, archive_results, assisted_workspace,
                            automate, now, record_result, save_report, update_rehearsal)

ASSETS = Path(__file__).with_name("acceptance_gui")
TASKS = {key: {"id": key, "name": title, "route": route, "instructions": instructions, "expected": expected}
         for key, title, route, instructions, expected in WALKTHROUGHS}
RATINGS = ("PASS", "NEEDS IMPROVEMENT", "FAIL", "SKIP")
MAX_IMAGE = 16 * 1024 * 1024
MAX_JSON_REQUEST = 65536
CAPTURE_TIMEOUT = 45
IMAGE_TYPES = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp"}


class Runner:
    def __init__(self, output, report, mode):
        self.output = output
        self.report = report
        self.mode = mode
        self.lock = RLock()
        self.lifetime = ExitStack()
        self.base = ""
        self.frame_origin = ""
        self.preparation = "not_prepared"
        self.preparation_error = ""
        self.package = None
        self.worker = None
        self.rehearsal_worker = None
        self.rehearsal = ""
        self.rehearsal_status = "not_prepared"
        self.rehearsal_error = ""
        self.current_check = ""
        self.error = ""
        self.pausing = False
        self.stopping = False
        self.case_names = [case.id() for case in acceptance_cases()]
        self.ready = bool(shutil.which("pandoc"))
        try:
            self.chrome = chrome_path()
        except DiagramUnavailable:
            self.chrome = None

    def save(self):
        save_report(self.output, self.report)

    def snapshot(self):
        with self.lock:
            config = self.report["configuration"]
            packages = config["python_packages"]
            node_version = config["node"].removeprefix("v").split(".")[:2]
            data = {**self.report, "tasks": list(TASKS.values()), "case_names": self.case_names,
                    "mode": self.mode, "running": bool(self.worker and self.worker.is_alive() and self.preparation != "preparing"),
                    "current_check": self.current_check, "error": self.error,
                    "preparation": self.preparation, "preparation_error": self.preparation_error,
                    "workspace": self.base, "fixture_path": str(self.package or ""),
                    "rehearsal": self.rehearsal, "rehearsal_status": self.rehearsal_status,
                    "rehearsal_error": self.rehearsal_error,
                    "capture_available": bool(self.chrome and self.base),
                    "prerequisites": {"Pandoc": self.ready, "Chrome or Chromium": bool(self.chrome),
                                      "Browser test client": packages["websocket-client"] != "unavailable",
                                      "Node.js": len(node_version) == 2 and all(part.isdecimal() for part in node_version)
                                      and tuple(map(int, node_version)) >= (22, 12),
                                      "Diagram packages": all(version != "unavailable" for version in config["diagram_packages"].values()),
                                      "PDF support": all(packages[name] != "unavailable" for name in ("reportlab", "pypdf", "fonttools"))}}
            return json.dumps(data, ensure_ascii=False).encode("utf-8")

    def start(self, selected=""):
        with self.lock:
            if self.mode == "assisted":
                raise ValueError("Start the runner in both or auto mode to run automated checks.")
            if self.worker and self.worker.is_alive():
                raise ValueError("Automated checks are already running.")
            if selected and selected not in self.case_names:
                raise ValueError("Choose a listed acceptance check.")
            done = {row["name"] for row in self.report["automated"]}
            cases = [case for case in acceptance_cases()
                     if (case.id() == selected if selected else case.id() not in done)]
            self.pausing = False
            self.error = ""
            self.worker = Thread(target=self.work, args=(cases,), daemon=True)
            self.worker.start()

    def work(self, cases):
        try:
            if cases and not self.ready:
                for case in cases:
                    self.record({"name": case.id(), "status": "BLOCKED", "category": "prerequisite",
                                 "feedback": "Install Pandoc and restart the runner.", "artifacts": []})
            elif cases:
                path = self.output / "artifacts" / "automated.log"
                path.parent.mkdir(exist_ok=True)
                with path.open("a", encoding="utf-8") as log:
                    automate(self.output, self.report, cases=cases, stream=log,
                             started=self.started, recorded=self.record)
            if self.mode == "both" and len(self.report["automated"]) == len(self.case_names):
                self.prepare_workspace()
        except (OSError, ValueError, RuntimeError, KeyError) as error:
            with self.lock:
                self.error = str(error)
        finally:
            with self.lock:
                self.current_check = ""

    def started(self, name):
        with self.lock:
            self.current_check = name

    def record(self, row):
        with self.lock:
            record_result(self.report, "automated", row)
            self.save()
            return self.pausing or self.stopping

    def start_preparation(self):
        with self.lock:
            if self.mode == "auto":
                raise ValueError("Use the assisted or combined mode to prepare a workspace.")
            if self.base or self.preparation == "preparing":
                return
            if self.worker and self.worker.is_alive():
                raise ValueError("Wait for the automated checks to finish.")
            self.pausing = False
            self.preparation = "preparing"
            self.preparation_error = ""
            self.worker = Thread(target=self.prepare_workspace, daemon=True)
            self.worker.start()

    def prepare_workspace(self):
        with self.lock:
            if self.stopping or self.pausing or self.base:
                return
            self.preparation = "preparing"
            self.preparation_error = ""
            self.current_check = ""
        try:
            if not shutil.which("pandoc"):
                raise ValueError("Pandoc is required. Install it and retry, or restart the runner if your PATH changed.")
            base, package = self.lifetime.enter_context(
                assisted_workspace(self.output, self.report, frame_origin=self.frame_origin)
            )
        except (OSError, ValueError, RuntimeError, KeyError) as error:
            with self.lock:
                self.preparation, self.preparation_error = "failed", str(error)
        else:
            with self.lock:
                self.base, self.package = base, package
                self.preparation = "ready"

    def task(self, key):
        if self.mode == "auto" or key not in TASKS:
            raise ValueError("Choose a listed assisted task.")
        return next((row for row in self.report["assisted"] if row["id"] == key),
                    {**TASKS[key], "status": "", "feedback": "", "artifacts": []})

    def start_rehearsal(self):
        if not self.base or self.mode == "auto":
            raise ValueError("Prepare the assisted workspace before starting an update rehearsal.")
        if self.rehearsal_status in ("preparing", "ready"):
            return
        self.rehearsal_status, self.rehearsal_error = "preparing", ""
        self.rehearsal_worker = Thread(target=self.prepare_rehearsal, daemon=True)
        self.rehearsal_worker.start()

    def prepare_rehearsal(self):
        try:
            base = self.lifetime.enter_context(update_rehearsal(self.output))
        except (OSError, ValueError, AssertionError) as error:
            with self.lock:
                self.rehearsal_status, self.rehearsal_error = "failed", str(error)
        else:
            with self.lock:
                self.rehearsal, self.rehearsal_status = base, "ready"

    def write_task(self, row, *, retest=False):
        record_result(self.report, "assisted", row, supersede=retest)
        self.save()

    def annotate(self, data):
        row = self.task(data["task"]).copy()
        status, feedback = data["status"], data["feedback"]
        if status not in ("", *RATINGS) or not isinstance(feedback, str) or len(feedback) > 6000:
            raise ValueError("Choose a listed assessment and keep comments under 6,000 characters.")
        self.write_task({**row, "status": status, "feedback": feedback})
        return row["id"]

    def attach(self, key, data):
        row = self.task(key).copy()
        mime = next((mime for mime, ext in IMAGE_TYPES.items() if RASTER_TYPES[ext](data)), "")
        if not mime or len(data) < 32 or len(data) > MAX_IMAGE:
            raise ValueError("Choose a PNG, JPEG or WebP screenshot up to 16 MiB.")
        if mime == "image/png" and (data[12:16] != b"IHDR" or data[-8:-4] != b"IEND"):
            raise ValueError("The PNG screenshot is incomplete.")
        if mime == "image/jpeg" and not data.endswith(b"\xff\xd9"):
            raise ValueError("The JPEG screenshot is incomplete.")
        if mime == "image/webp" and int.from_bytes(data[4:8], "little") + 8 != len(data):
            raise ValueError("The WebP screenshot is incomplete.")
        artifacts = row["artifacts"]
        folder = self.output / "artifacts"
        folder.mkdir(exist_ok=True)
        size = sum(path.stat().st_size for path in folder.glob("assisted-*-*") if path.is_file() and not path.is_symlink())
        if len(artifacts) >= 8 or size + len(data) > 96 * 1024 * 1024:
            raise ValueError("Remove an attachment before adding more screenshots.")
        ref = f"artifacts/assisted-{key}-{secrets.token_hex(8)}.{IMAGE_TYPES[mime]}"
        with self.output_path(ref).open("xb") as stream:
            stream.write(data)
        self.write_task({**row, "artifacts": [*artifacts, ref]})
        return ref

    def output_path(self, ref):
        path = self.output / ref
        if path.resolve() != path or not path.is_relative_to(self.output):
            raise ValueError("Choose a report artifact inside the output folder.")
        return path

    def remove(self, key, ref):
        row = self.task(key).copy()
        if ref not in row["artifacts"] or not ref.startswith(f"artifacts/assisted-{key}-"):
            raise ValueError("Choose a screenshot attached to this task.")
        self.write_task({**row, "artifacts": [name for name in row["artifacts"] if name != ref]})
        if not any(ref in entry["result"]["artifacts"] for entry in self.report["history"]):
            self.output_path(ref).unlink(missing_ok=True)

    def capture(self, key):
        with self.lock:
            route = self.task(key)["route"]
            base, chrome = (self.rehearsal if key == "update" else self.base), self.chrome
        if not chrome or not base or not route:
            raise ValueError("Capture requires Chrome and a prepared test application page.")
        with TemporaryDirectory(prefix="kbforge-capture-") as directory:
            path = Path(directory) / "test-page.png"
            try:
                subprocess.run([chrome, "--headless", f"--user-data-dir={directory}/profile",
                                "--no-first-run", "--disable-background-networking", "--disable-extensions",
                                "--disable-sync", "--disable-component-update", "--no-proxy-server", "--window-size=1200,900",
                                f"--screenshot={path}", base + route], stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, check=True, timeout=CAPTURE_TIMEOUT)
            except subprocess.TimeoutExpired as error:
                raise ValueError("Chrome timed out capturing the isolated page. Paste an image or choose a screenshot file.") from error
            with self.lock:
                return self.attach(key, path.read_bytes())

    def artifact(self, ref):
        with self.lock:
            rows = self.report["automated"] + self.report["assisted"]
            if ref not in {asset for row in rows for asset in row["artifacts"]}:
                raise ValueError("This report does not reference that artifact.")
            return self.output_path(ref)

    def export(self):
        with self.lock:
            self.report["extra_artifacts"] = [name for name in ("assisted-workspace.log", "artifacts/automated.log")
                                              if self.output_path(name).is_file()]
            self.save()
            return archive_results(self.output, self.report)

    def close(self):
        with self.lock:
            self.stopping = True
            self.pausing = True
        if self.worker:
            self.worker.join()
        if self.rehearsal_worker:
            self.rehearsal_worker.join()
        self.lifetime.close()


class BrowserHandler(BaseHTTPRequestHandler):
    def __init__(self, runner, token, *args):
        self.runner, self.token = runner, token
        super().__init__(*args)

    def log_message(self, *_):
        pass

    def send(self, data, kind="application/json", code=200, *, name=None):
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy",
                         "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
                         "img-src blob:; frame-src http://127.0.0.1:*; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        if name:
            self.send_header("Content-Disposition", f'attachment; filename="{name}"')
        self.end_headers()
        with suppress(BrokenPipeError, ConnectionResetError):
            self.wfile.write(data)

    def json(self, value, code=200):
        self.send(json.dumps(value, ensure_ascii=False).encode("utf-8"), code=code)

    def reject(self, message, *, post):
        # Windows can reset the connection on close if a rejected POST body is still unread.
        lengths = self.headers.get_all("Content-Length", [])
        if (post and len(lengths) == 1 and re.fullmatch(r"[0-9]{1,5}", lengths[0])
                and int(lengths[0]) <= MAX_JSON_REQUEST):
            timeout = self.connection.gettimeout()
            self.connection.settimeout(1)
            try:
                with suppress(OSError):
                    self.rfile.read(int(lengths[0]))
            finally:
                self.connection.settimeout(timeout)
        self.json({"error": message}, 403)

    def handle_request(self, *, post=False):
        host = f"127.0.0.1:{self.server.server_port}"
        if self.headers.get_all("Host") != [host]:
            self.reject("Unexpected host.", post=post)
            return
        url = urlsplit(self.path)
        assets = {"/": ("index.html", "text/html"), "/ui.css": ("ui.css", "text/css"),
                  "/ui.js": ("ui.js", "text/javascript")}
        if not post and self.path in assets:
            name, kind = assets[self.path]
            self.send((ASSETS / name).read_bytes(), f"{kind}; charset=utf-8")
            return
        if (not secrets.compare_digest(self.headers.get("X-KB-Acceptance", "").encode(), self.token.encode())
                or post and self.headers.get_all("Origin") != [f"http://{host}"]):
            self.reject("Open the session URL printed by the runner.", post=post)
            return
        try:
            query = parse_qs(url.query)
            args = {key: values[0] for key, values in query.items()}
            if post:
                self.write(url.path, args)
            else:
                self.read(url.path, args)
        except (ValueError, KeyError, TypeError) as error:
            self.json({"error": str(error)}, 400)
        except (OSError, subprocess.SubprocessError) as error:
            self.json({"error": f"The runner could not complete the request. {error}"}, 500)

    def read(self, path, args):
        if path == "/api/state":
            self.send(self.runner.snapshot())
        elif path == "/api/export":
            package = self.runner.export()
            self.send(package.read_bytes(), "application/zip", name=package.name)
        elif path == "/api/fixture" and self.runner.package:
            file = self.runner.package
            self.send(file.read_bytes(), "application/zip", name=file.name)
        elif path == "/api/artifact":
            file = self.runner.artifact(args["file"])
            kind = next((mime for mime, ext in IMAGE_TYPES.items() if file.suffix == "." + ext), "text/plain; charset=utf-8")
            self.send(file.read_bytes(), kind)
        else:
            self.json({"error": "Page unavailable."}, 404)

    def write(self, path, args):
        size = int(self.headers.get("Content-Length", "-1"))
        if size < 0 or size > (MAX_IMAGE if path == "/api/attach" else MAX_JSON_REQUEST):
            raise ValueError("The request exceeds the upload limit.")
        data = self.rfile.read(size)
        if path == "/api/capture":
            self.json({"artifact": self.runner.capture(args["task"])})
            return
        runner = self.runner
        with runner.lock:
            if path == "/api/attach":
                self.json({"artifact": runner.attach(args["task"], data)})
                return
            payload = json.loads(data.decode("utf-8"))
            if not isinstance(payload, dict):
                raise ValueError("Expected a JSON object.")
            if path == "/api/task":
                runner.annotate(payload)
            elif path == "/api/navigate":
                runner.task(payload["task"])
                runner.report["assisted_cursor"] = payload["task"]
                runner.save()
            elif path == "/api/retest":
                row = runner.task(payload["task"])
                runner.write_task({**row, "status": "", "feedback": "", "artifacts": []}, retest=True)
            elif path == "/api/remove":
                runner.remove(payload["task"], payload["file"])
            elif path == "/api/run":
                runner.start(payload.get("check", ""))
            elif path == "/api/prepare":
                runner.start_preparation()
            elif path == "/api/rehearsal":
                runner.start_rehearsal()
            elif path == "/api/layout":
                percent, layout = payload["app_percent"], payload["layout"]
                if type(percent) is not int or not 40 <= percent <= 82 or layout not in ("split", "separate"):
                    raise ValueError("Choose a supported workspace layout and divider position.")
                runner.report["ui_preferences"] = {"app_percent": percent, "layout": layout}
                runner.save()
            elif path == "/api/pause":
                runner.pausing = True
                runner.save()
            else:
                self.json({"error": "Page unavailable."}, 404)
                return
        self.json({"ok": True})

    def do_GET(self):
        self.handle_request()

    def do_POST(self):
        self.handle_request(post=True)


def run_gui(output, report, mode):
    runner = Runner(output, report, mode)
    token = secrets.token_urlsafe(32)
    with ThreadingHTTPServer(("127.0.0.1", 0), partial(BrowserHandler, runner, token)) as server:
        runner.frame_origin = f"http://127.0.0.1:{server.server_port}"
        url = f"{runner.frame_origin}/#{token}"
        print(f"Open the acceptance runner at {url}", flush=True)
        if mode == "assisted":
            runner.start_preparation()
        elif not report["automated"]:
            runner.start()
        elif len(report["automated"]) == len(runner.case_names) and mode == "both":
            runner.start_preparation()
        webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            runner.close()
    return 0
