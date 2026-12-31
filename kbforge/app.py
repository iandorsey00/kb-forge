"""A browser workspace for one portable collection, local by default."""

import argparse
import base64
import hashlib
import hmac
import json
import os
from contextlib import nullcontext, suppress
from datetime import date
from functools import partial
from http.server import BaseHTTPRequestHandler
from ipaddress import ip_address
from pathlib import Path
import re
import secrets
import shutil
import sys
from tempfile import TemporaryDirectory, TemporaryFile
from urllib.parse import parse_qs, quote, urlencode, urlsplit

from . import chat, release_version, workspace_search
from .backup import backup_collections, backup_schedule, run_scheduled_backup
from .catalog import PUBLIC_GROUPS, WORKSPACE_GROUPS, category_search_text, clean_category, group_values
from .collection_manager import CollectionWorkspaces
from .collection_settings import config_fingerprint, suggested_review_date
from .collection_ui import CollectionPages
from .knowledge import knowledge_report
from .package import export_packages, import_package, write_packages
from .network import (
    AddressHTTPServer,
    WORKSPACE_HEALTH,
    authority,
    browser_address,
    discover_interfaces,
    print_interfaces,
    require_assigned_address,
)
from .theme import export_theme, import_theme
from .pdf import IMAGE_SUFFIXES, export_pdf, pdf_available, pdf_filename, theme_asset
from .presentation import original_mode, valid_source_date
from .publishing import (
    export_html,
    export_pdfs,
    article_url,
    branded_article,
    esc,
    image_data,
    render_body,
    workspace_palette,
)
from .site_release import change_lines, copy_site, publish_site, rollback_site
from .collaboration import clone_site, push_site
from .fonts import web_fonts
from .repository import (
    ASSET,
    LIST_FIELDS,
    STATUSES,
    Repository,
    custom_value_matches,
    initialize_collection,
    image_width,
    initial_draft,
    load_article,
    parse_article,
    record_article_edit,
    save_article,
    validate_review_deadline,
)

from .update import RELEASES_URL, stable_update, update_available, update_checkout
from .supervisor import ChildSession, identity, launcher_cli
from .renumber import id_operation, renumber, renumber_all
from .migrate import MIGRATIONS, migrate_articles
from .management import Management, hidden
from .governance_ui import Governance
from .proposal_ui import DOWNLOAD as PROPOSAL_DOWNLOAD, EXPORT as PROPOSAL_EXPORT, PAGE as PROPOSALS, ProposalPages
from .revision_proposals import MAX_EDITIONS as MAX_PROPOSAL_EDITIONS
from .article_changes import require_clean, recover_article_update
from .history import snapshot
from .governance import OUTCOMES, REVIEWS, assess
from .workspace_ui import action_menu, checkbox, classification_control, custom_control, display_date, read_classification, review_deadline
from .authoring_spec import authoring_spec
from .diagrams import diagram_status
from .importing import inspect_import, install_import, load_sources
from .source_catalog_ui import PAGE as SOURCE_CATALOG, ROUTES as SOURCE_ROUTES, SourceCatalogPages
from .source_profile_ui import ASSIGNMENTS as SOURCE_ASSIGNMENTS

STYLE = Path(__file__).with_name("style.css")
PLAIN_TEXT = "text/plain; charset=utf-8"
FIELDS = {
    "title": "Title",
    "description": "Description",
    "owner": "Owner",
    "products": "Products",
    "categories": "Categories",
    "regions": "Regions",
    "countries": "Countries",
    "tags": "Keywords and tags",
    "related": "Related articles",
    "review_on": "Next review date",
}


CLASSIFICATION_FIELDS = (*LIST_FIELDS, "related")
MERMAID_EXAMPLE = "```mermaid\nflowchart TD\n    A[Check status] --> B[Record result]\n```"


def select(name, label, values, selected="", empty="", *, form_id=""):
    options = f'<option value="">{esc(empty)}</option>' if empty else ""
    for value, title in values:
        active = " selected" if value == selected else ""
        options += f'<option value="{esc(value)}"{active}>{esc(title)}</option>'
    form = f' form="{form_id}"' if form_id else ""
    return f'<label>{esc(label)}<select name="{name}"{form}>{options}</select></label>'


def field(name, label, value="", kind="text", required=False, *, form_id=""):
    form = f' form="{form_id}"' if form_id else ""
    return (
        f'<label>{esc(label)}<input name="{name}" type="{kind}" value="{esc(value)}"{form}'
        + (" required" if required else "")
        + "></label>"
    )


def table(headers, rows, *, scroll_label=""):
    if not rows:
        return '<p class="muted">No results.</p>'
    head = "".join(f"<th>{esc(label)}</th>" for label in headers)
    body = "".join(
        "<tr>" + "".join(f"<td>{cell}</td>" for cell in row) + "</tr>" for row in rows
    )
    region = f' role="region" aria-label="{esc(scroll_label)}" tabindex="0"' if scroll_label else ""
    return f'<div class="table-wrap"{region}><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>'


def catalog_rows(repo):
    return [(path, meta) for path, meta, _, error in repo.scan() if not error]


CATALOG_PAGE_SIZE = 25


class Handler(CollectionPages, Governance, Management, ProposalPages, SourceCatalogPages, BaseHTTPRequestHandler):
    def __init__(self, repo, token, *args):
        self.repo = repo
        self.token = token
        super().__init__(*args)

    def log_request(self, code="-", size="-"):
        if self.path.partition("?")[0] in workspace_search.ROUTES:
            self.log_message('"%s %s" %s %s', self.command, self.path.partition("?")[0], code, size)
        else:
            super().log_request(code, size)

    def send_content(self, body, status=200, content_type="text/html; charset=utf-8", *, disposition=None):
        data = body.encode("utf-8") if isinstance(body, str) else body
        # Browser previews can be cancelled when the author navigates or types again.
        with suppress(ConnectionError):
            self.content_headers(status, content_type, len(data), disposition)
            self.wfile.write(data)

    def content_headers(self, status, content_type, size, disposition):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(size))
        if disposition:
            self.send_header("Content-Disposition", disposition)
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; style-src 'self' 'unsafe-inline'; img-src data:; font-src 'self'; "
            "script-src 'self'; connect-src 'self'; form-action 'self'; base-uri 'none'; "
            f"frame-ancestors {self.frame_ancestors()}",
        )
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()

    def frame_ancestors(self):
        return "'none'"

    def page(self, title, body, status=200, *, publication=False, editor=False):
        manager = getattr(self.server, "collection_manager", None)
        brand = self.repo.config.get("workspace", {}) if self.repo else {}
        publishing_brand = self.repo.config["branding"] if self.repo else {}
        name = esc(brand.get("name") or publishing_brand.get("name") or "KB Forge")
        css = workspace_palette(brand, publishing_brand)
        collection_key = hashlib.sha256(str(self.repo.root).encode("utf-8")).hexdigest() if self.repo else ""
        logo = ""
        if brand.get("logo"):
            try:
                src = image_data(theme_asset(self.repo, brand["logo"], IMAGE_SUFFIXES))
                logo = f'<img class="workspace-logo" src="{esc(src)}" alt="">'
            except (ValueError, OSError):
                pass
        show_name = not logo or brand.get("show_name", True)
        brand_label = "" if show_name else f' aria-label="{name}"'
        brand_text = f'<span class="workspace-title" title="{name}">{name}</span>' if show_name else ""
        fonts = '<link rel="stylesheet" href="/fonts.css">' if publication or editor else ""
        layout = ' class="editor-page"' if editor else ""
        recovery_script = '<script src="/editor-recovery.js" defer></script>' if editor else ""
        viewer_script = '<script src="/image-viewer.js" defer></script>' if "data-image-viewer" in body else ""
        route = urlsplit(self.path).path
        brand_current = ' aria-current="page"' if route == "/" else ""
        catalog_current = ' aria-current="page"' if route == "/catalog" else ""
        settings_current = ' aria-current="page"' if route == "/settings" else ""
        search = """
<form class="workspace-search" action="/catalog" role="search">
<input type="search" name="q" aria-label="Search articles" placeholder="Search articles">
<button>Search</button></form>"""
        links = (f'<a href="/catalog"{catalog_current}>Catalog</a>'
                 f'<a class="workspace-settings" href="/settings"{settings_current}>Settings</a>' +
                 action_menu("Create", (("New article", "/create"), ("Import article", "/import")))) if self.repo else ""
        if workspace_search.access(self):
            current = ' aria-current="page"' if route == "/search" else ""
            links += f'<a href="/search"{current}>Intelligent Search</a>'
        if chat.review_enabled(self):
            links += '<a href="/chat">Chat</a>'
        if self.has_source_catalog():
            current = ' aria-current="page"' if route in SOURCE_ROUTES else ""
            links += f'<a href="{SOURCE_CATALOG}"{current}>Sources</a>'
        if not self.repo:
            search = ""
        self.send_content(
            f"""<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{esc(title)} | {name}</title><link rel="stylesheet" href="/style.css">{fonts}
<body data-collection="{collection_key}"{' data-supervised="yes"' if manager and manager.supervisor else ''} style="{esc(css)}">
<nav class="site" aria-label="Workspace"><strong class="workspace-brand"><a href="/"{brand_current}{brand_label}>{logo}{brand_text}</a></strong>
<div class="workspace-links">{links}</div>
{search}</nav>
<main{layout}>{body}</main><footer class="workspace-footer"><span>KB Forge {esc(release_version())}</span>
<a href="{RELEASES_URL.removesuffix('/releases')}" rel="noreferrer">GitHub</a></footer>
{recovery_script}{viewer_script}<script src="/app.js" defer></script></body></html>""",
            status,
        )

    def form_token(self):
        return f'<input type="hidden" name="_token" value="{self.token}">'

    def dispatch(self, method):
        manager = getattr(self.server, "collection_manager", None)
        mutation = method == "POST" and self.path.partition("?")[0] not in ({"/chat", "/chat/reader"} | workspace_search.POST)
        with manager.write_lock if manager and mutation else nullcontext():
            self.dispatch_request(method, manager)

    def dispatch_request(self, method, manager):
        # Only the numeric address bound by the workspace is an accepted Host.
        ip = ip_address(self.server.server_address[0])
        port = self.server.server_port
        address = authority(ip, port)
        host = address.removesuffix(":80") if port == 80 else address
        hosts = self.headers.get_all("Host", [])
        if len(hosts) != 1 or hosts[0].lower() not in (host, address):
            self.send_error(400, "Use the workspace address printed at startup.")
            return
        if not self.path.startswith("/") or self.path.startswith("//"):
            self.send_error(400, "Invalid request target.")
            return
        if manager and manager.closing and method == "POST":
            self.send_error(503, "KB Forge is shutting down. Try again after reopening the workspace.")
            return
        origins = self.headers.get_all("Origin", [])
        if (
            method == "POST"
            and origins != [f"http://{host}"]
            and (origins or not ip.is_loopback)
        ):
            self.send_error(403, "Open the form at the workspace address and try again.")
            return
        target = urlsplit(self.path)
        supervisor = manager.supervisor if manager else None
        if method == "GET" and target.path == "/restart-status" and supervisor:
            ticket = target.query.removeprefix("ticket=")
            result = supervisor.outcome(ticket) or supervisor.progress(ticket) or {"status": "waiting"}
            self.send_content(json.dumps(result), content_type="application/json")
            return
        try:
            if self.repo:
                if manager:
                    self.repo = Repository(self.repo.root)
                    manager.check_output_paths(self.repo)
                    signature = config_fingerprint(self.repo.config)
                    self.token = hmac.digest(self.token.encode(), signature.encode(), "sha256").hex()
                require_clean(self.repo.path("registry"))
        except ValueError as error:
            self.send_content(str(error), 503, PLAIN_TEXT)
            return
        if method == "GET" and target.path == "/health":
            if supervisor and secrets.compare_digest(self.headers.get("X-KB-Supervisor", "").encode(),
                                                      supervisor.proof.encode()):
                proof = {"generation": supervisor.generation, "revision": supervisor.revision,
                         "identity": identity(self.server.collection_root)}
                self.send_content(json.dumps(proof), content_type="application/json")
            elif supervisor and (not supervisor.enabled() or manager.restart_required):
                self.send_content("KB Forge update or startup in progress.", 503, PLAIN_TEXT)
            else:
                self.send_content(WORKSPACE_HEALTH, content_type=PLAIN_TEXT)
            return
        if supervisor and method == "POST" and (not supervisor.enabled() or manager.restart_required):
            self.send_content("KB Forge is restarting. Reopen this form when the workspace is ready.", 503, PLAIN_TEXT)
            return
        values = {}
        try:
            params = parse_qs(target.query, keep_blank_values=True, max_num_fields=60)
            if method == "POST":
                # Keep form mutations tied to this server process and bound upload size.
                size = int(self.headers.get("Content-Length", "0"))
                limit = 24 * 1024 * 1024 if target.path in ("/import", "/import/docx", "/import/documents", PROPOSALS) else 12 * 1024 * 1024
                if target.path in ({"/chat", "/chat/reader"} | workspace_search.POST):
                    limit = 65536
                if target.path in ({"/chat/reader"} | workspace_search.POST) and (
                    target.query or origins != [f"http://{host}"] or self.headers.get_all("X-KB-Search" if target.path in workspace_search.POST else "X-KB-Chat") != ["1"]
                    or len(self.headers.get_all("Content-Length", [])) != 1 or "Transfer-Encoding" in self.headers
                ):
                    return self.send_content("{}", 403, chat.JSON)
                if not 0 < size <= limit:
                    raise ValueError("The form is empty or exceeds the upload limit.")
                if (
                    self.headers.get_content_type()
                    != "application/x-www-form-urlencoded"
                ):
                    raise ValueError("Unsupported form format.")
                form = parse_qs(
                    self.rfile.read(size).decode("utf-8"),
                    keep_blank_values=True,
                    max_num_fields=((14 + len(self.repo.custom_fields)) * 24 if self.repo and target.path == "/import" else 0) + 60 + (
                        len(self.repo.custom_fields)
                        if self.repo and target.path in ("/create", "/edit")
                        else MAX_PROPOSAL_EDITIONS if target.path == PROPOSAL_EXPORT
                        else 50 if target.path == SOURCE_ASSIGNMENTS else 0
                    ),
                )
                if target.path in ({"/chat", "/chat/reader"} | workspace_search.POST) and (
                    any(len(items) != 1 for items in form.values()) or params.keys() & form.keys()
                ):
                    return self.send_content("{}", 400, chat.JSON)
                params.update(form)
                if not secrets.compare_digest(
                    form.get("_token", [""])[0].encode(), self.token.encode()
                ):
                    if self.headers.get("Accept") == "text/plain":
                        self.send_content("Reload the editor and try again.", 403, PLAIN_TEXT)
                        return
                    self.page(
                        "Forbidden",
                        "<h1>Forbidden</h1><p>Reload the form and try again. The workspace or collection settings may have changed.</p>",
                        403,
                    )
                    return
            if getattr(self.server, "restart_required", False) and target.path not in (
                "/updates",
                "/style.css",
                "/app.js",
                "/update-status",
            ):
                self.page(
                    "Restart required",
                    "<h1>Restart required</h1><p>Restart KB Forge to load the installed update.</p>",
                    503,
                )
                return
            values = {key: items[0] for key, items in params.items()}
            if target.path == "/bulk" and "edition" in params:
                values["edition"] = ",".join(params["edition"])
            if target.path == PROPOSAL_EXPORT and method == "POST":
                values["edition"] = form.get("edition", [])
            if target.path == SOURCE_ASSIGNMENTS and method == "POST":
                values["source_records"] = form.get("source_record", [])
            if target.path == "/chat/reader" and method == "POST":
                if not chat.review_enabled(self) or os.getenv("KBFORGE_CHAT_READER") != "1":
                    return self.send_content("{}", 403, chat.JSON)
                from .chat_reader import workspace
                return workspace(self, values)
            if target.path == "/chat" or (method == "GET" and target.path in (
                "/chat.js", "/chat/reader.js", "/chat/reader.css"
            )):
                return chat.workspace(self, method, target.path, values)
            if target.path in workspace_search.ROUTES:
                return workspace_search.workspace(self, method, target.path, values)
            if target.path in SOURCE_ROUTES:
                self.source_dispatch(method, target.path, values)
                return
            route = {
                ("GET", "/"): self.dashboard,
                ("GET", "/catalog"): self.catalog,
                ("GET", "/create"): self.create_form,
                ("POST", "/create"): self.create,
                ("GET", "/import"): self.import_start,
                ("POST", "/import"): self.import_progress,
                ("GET", "/import/docx"): self.document_batch_page,
                ("GET", "/import/documents"): self.document_batch_page,
                ("POST", "/import/docx"): self.document_batch_action,
                ("POST", "/import/documents"): self.document_batch_action,
                ("GET", "/import/spreadsheet"): self.spreadsheet_batch,
                ("POST", "/import/spreadsheet"): self.spreadsheet_batch,
                ("GET", "/document-import.js"): lambda _: self.send_content(
                    Path(__file__).with_name("document-import.js").read_bytes(), content_type="text/javascript; charset=utf-8"
                ),
                ("GET", PROPOSALS): self.proposal_page,
                ("POST", PROPOSALS): self.proposal_action,
                ("POST", PROPOSAL_EXPORT): self.proposal_export,
                ("GET", PROPOSAL_DOWNLOAD): self.proposal_download,
                ("GET", "/authoring-spec"): self.download_authoring_spec,
                ("GET", "/trash"): self.trash_index,
                ("GET", "/history"): self.revision_history,
                ("POST", "/history"): self.confirm_restore,
                ("GET", "/review"): self.review_form,
                ("POST", "/review"): self.complete_review,
                ("GET", "/publications"): lambda query: self.publication_manager({"destination": query.get("destination")}),
                ("POST", "/publications"): self.publication_manager,
                ("GET", "/bulk"): lambda query: self.bulk_editor({"edition": query.get("edition", "")}),
                ("POST", "/bulk"): self.bulk_editor,
                ("GET", "/manage"): self.manage_article,
                ("POST", "/manage"): self.manage_confirm,
                ("GET", "/diagnostics"): self.diagnostics,
                ("GET", "/settings"): self.settings_home,
                ("POST", "/diagnostics"): self.diagnostics,
                ("GET", "/validate"): self.validation,
                ("GET", "/updates"): self.updates,
                ("GET", "/update-status"): lambda _: self.send_content(
                    self.update_label(), content_type="text/plain; charset=utf-8"
                ),
                ("POST", "/updates"): self.apply_update,
                ("POST", "/editor-activity"): self.editor_activity,
                ("GET", "/article"): self.article,
                ("GET", "/edit"): self.edit_form,
                ("POST", "/edit"): self.edit,
                ("POST", "/preview"): self.preview,
                ("POST", "/image"): self.upload,
                ("GET", "/publish"): self.publish,
                ("GET", "/pdf"): self.pdf,
                ("GET", "/package"): self.download_package,
                ("GET", "/fonts.css"): self.font_css,
                ("GET", "/font"): self.font_file,
                ("GET", "/style.css"): lambda _: self.send_content(
                    STYLE.read_bytes(), content_type="text/css"
                ),
                ("GET", "/app.js"): lambda _: self.send_content(
                    STYLE.with_name("app.js").read_bytes(),
                    content_type="text/javascript",
                ),
                ("GET", "/image-viewer.js"): lambda _: self.send_content(
                    STYLE.with_name("image-viewer.js").read_bytes(), content_type="text/javascript",
                ),
                ("GET", "/editor-recovery.js"): lambda _: self.send_content(
                    STYLE.with_name("editor-recovery.js").read_bytes(),
                    content_type="text/javascript",
                ),
            }.get((method, target.path))
            if not self.repo:
                if method == "GET" and target.path == "/":
                    route = self.collections
                elif target.path not in ("/style.css", "/app.js"):
                    route = None
            route = self.collection_routes().get((method, target.path), route)
            if route is None:
                self.page("Page unavailable", "<h1>Page unavailable</h1>", 404)
            else:
                route(values)
        except FileExistsError:
            self.page(
                "Edition exists",
                "<h1>Edition already exists</h1><p>Open it from the catalog to edit it.</p>",
                409,
            )
        except (ValueError, OSError, KeyError, TypeError) as error:
            if method == "POST" and self.headers.get("Accept") == "text/plain":
                self.send_content(str(error), 400, PLAIN_TEXT)
                return
            back = ""
            if target.path in ("/article", "/edit", "/publish", "/pdf") and values:
                try:
                    edit_url = esc(article_url(self.path_from(values), "edit"))
                    back = f'<p><a href="{edit_url}">Return to the editor</a></p>'
                except ValueError:
                    pass
            if target.path in ("/history", "/review") and values:
                with suppress(ValueError):
                    href = article_url(self.path_from(values))
                    back = f'<p><a href="{esc(href)}">Return to the article</a></p>'
            elif target.path == "/bulk":
                back = '<p><a href="/catalog">Return to the catalog</a></p>'
            elif target.path == "/publications":
                href = "/publications?" + urlencode({"destination": values.get("destination", "")})
                back = f'<p><a href="{esc(href)}">Return to the Publication manager</a></p>'
            elif target.path.startswith("/collection"):
                back = f'<p><a href="{esc(target.path)}">Return to the collection tool</a></p>'
            elif target.path in ("/import/docx", "/import/documents"):
                back = '<p><a href="/import/documents">Return to the saved document batch</a></p>'
            elif target.path in (PROPOSALS, PROPOSAL_EXPORT, PROPOSAL_DOWNLOAD):
                href = PROPOSALS + ("?" + urlencode({"batch": values["batch"]}) if values.get("batch") else "")
                back = f'<p><a href="{esc(href)}">Return to revision proposals</a></p>'
            self.page(
                "Request could not be completed",
                f"<h1>Request could not be completed</h1><p>{esc(error)}</p>{back}",
                400,
            )

    def do_GET(self):
        self.dispatch("GET")

    def do_POST(self):
        self.dispatch("POST")

    def redirect(self, location):
        self.send_response(303)
        self.send_header("Location", location)
        self.send_header("Content-Length", "0")
        self.end_headers()

    @staticmethod
    def update_return(value):
        if any(ord(char) < 32 or char == chr(92) for char in value):
            return "/"
        try:
            parts = urlsplit(value)
        except ValueError:
            return "/"
        allowed = ("/", "/catalog", "/article", "/edit", "/create", "/publish", "/validate", "/trash", "/diagnostics", "/history", "/review", "/publications", "/settings", "/collections", "/collection-settings", "/collection-backups")
        if parts.path not in allowed:
            return "/"
        return parts.path + ("?" + parts.query if parts.query else "")

    def updates(self, _):
        # Settings is a waypoint. The catalog is the default place to resume work.
        return_to = self.update_return(self.headers.get("Referer", ""))
        if return_to == "/settings":
            return_to = "/catalog"
        self.update_page(return_to=return_to)

    def editor_activity(self, values):
        manager = getattr(self.server, "collection_manager", None)
        draft = values.get("draft", "")
        if not manager or not manager.supervisor or not re.fullmatch(r"[a-f0-9]{32}", draft):
            raise ValueError("This editor activity report is unavailable.")
        manager.draft_activity(self.repo.root, draft, values.get("dirty") == "yes")
        self.send_content("", content_type=PLAIN_TEXT)

    def update_progress(self, ticket, return_to):
        self.page("Restarting KB Forge", f"""<h1>Updating KB Forge</h1>
<p role="status" data-restart-ticket="{esc(ticket)}" data-return="{esc(return_to)}">Preparing the replacement. This page will reconnect after the workspace is verified.</p>
<p>Keep the launcher running. If reconnection fails, use its terminal output and the update recovery instructions.</p>
<p><a href="{esc(return_to)}">Return to the workspace</a> · <a href="{RELEASES_URL}">Previous versions</a></p>""")

    def update_page(self, *, return_to="/", release=None, error=""):
        manager = getattr(self.server, "collection_manager", None)
        supervisor = manager.supervisor if manager else None
        back = f'<p><a href="{esc(return_to)}">Return to the workspace page</a></p>'
        if getattr(self.server, "restart_required", False):
            if supervisor and supervisor.pending:
                self.update_progress(supervisor.pending, return_to)
                return
            self.page("Restart required", "<h1>Update installed</h1>"
                      "<p>Restart KB Forge using the same launch command or scheduled task. "
                      "Keep its collection path, port, network address and environment settings.</p>"
                      "<p>Check /health at the existing workspace address before reopening any editor tabs. "
                      "Reload the page after the health check succeeds.</p>"
                      f'<p><a href="{RELEASES_URL}">Release notes and previous versions</a></p>{back}')
            return
        detail = "<p>Check for a stable release on this checkout’s configured upstream branch.</p>"
        if release is not None:
            detail = f"<p>Stable release <strong>{esc(release.tag)}</strong> is ready to install.</p>"
            if release.dependencies:
                detail += ("<p>Dependency files changed. Review the release notes and prepare the "
                           f"applicable packages before restart. {esc(', '.join(release.dependencies))}.</p>")
            if release.standards_changed:
                detail += ("<p>Collection standards or validation changed. Back up your collection "
                           "and check the release notes for any required migration.</p>")
        staged = getattr(self.server, "import_sessions", {})
        if any(session.sources for session in staged.values()):
            detail += "<p>An article import is staged. Confirm it or save its source before restarting.</p>"
        allowed = bool(release and not (supervisor and release.dependencies))
        if supervisor and release and release.dependencies:
            detail += "<p>Use the manual upgrade procedure for this release so you can prepare its dependencies first.</p>"
        if supervisor:
            detail += "<p>The launcher keeps the previous version and reconnects this tab after checking all open workspaces.</p>"
        action = "install" if allowed else "check"
        target = release.target if release else ""
        confirm = (checkbox("confirm", "I saved my work and am ready to restart after installation.",
                            control_id="update-confirm") if allowed else "")
        button = "Install stable update" if allowed else "Check for stable updates"
        notice = f'<p role="alert">{esc(error)}</p>' if error else ""
        self.page("Updates", f"""<h1>Update KB Forge</h1>{notice}{detail}
<p>Save open edits on connected devices and let imports and backups finish. This browser can check only its local recovery copies.</p>
<p data-update-drafts hidden role="status"></p>
<p>Release candidates are installed separately from stable updates. See the <a href="{RELEASES_URL}">release notes</a>.</p>
<form method="post" action="/updates">{self.form_token()}
<input type="hidden" name="return_to" value="{esc(return_to)}">
<input type="hidden" name="target" value="{esc(target)}">{confirm}
<button name="action" value="{action}" type="submit">{button}</button></form>{back}""")

    def update_label(self):
        if getattr(self.server, "restart_required", False):
            return "Restart app"
        owner = getattr(self.server, "collection_manager", self.server)
        if getattr(owner, "update_available", False):
            return "Update app…"
        return "Updates"

    def apply_update(self, values):
        manager = getattr(self.server, "collection_manager", None)
        supervisor = manager.supervisor if manager else None
        return_to = self.update_return(values.get("return_to", ""))
        action = values.get("action", "")
        if action == "install" and (values.get("confirm") != "yes"
                                     or not re.fullmatch(r"[a-f0-9]{40,64}", values.get("target", ""))):
            self.update_page(return_to=return_to, error="Check for updates and explicitly confirm installation.")
            return
        release = None
        error = ""
        with self.server.update_lock:
            if not getattr(self.server, "restart_required", False):
                try:
                    if action == "check":
                        release = supervisor.check() if supervisor else stable_update()
                        self.server.update_available = release is not None
                        if manager := getattr(self.server, "collection_manager", None):
                            manager.update_available = self.server.update_available
                        if release is None:
                            error = "No newer stable release is available on this upstream."
                    elif action == "install":
                        with self.server.write_lock:
                            if manager and (pending := manager.pending_work()):
                                raise ValueError(pending)
                            if supervisor:
                                release = supervisor.check()
                                if not release or release.target != values["target"]:
                                    raise ValueError("The stable release changed. Check for updates and confirm again.")
                                if release.dependencies:
                                    raise ValueError("Prepare a manual upgrade when dependency requirements change.")
                                ticket = secrets.token_hex(16)
                                try:
                                    supervisor.request(ticket, release.target, manager.addresses())
                                except OSError as failure:
                                    raise ValueError("The launcher could not stage the request. The workspace is still running.") from failure
                                manager.mark_restart()
                                self.update_progress(ticket, return_to)
                                return
                            result = update_checkout(expected=values["target"])
                            self.server.update_available = False
                            self.server.restart_required = bool(result)
                            if result and (manager := getattr(self.server, "collection_manager", None)):
                                manager.mark_restart()
                    else:
                        error = "Choose Check for stable updates to review the next release."
                except ValueError as failure:
                    error = f"{failure} Check git status --short and retry. To recover, launch a separate checkout of the previous stable tag with the existing collection."
        self.update_page(return_to=return_to, release=release, error=error)

    def dashboard(self, _):
        cards = self.health_dashboard()
        spec_download = (
            '<form class="menu-form" method="get" action="/authoring-spec">'
            '<label for="spec-language">Authoring specification language</label>'
            '<select id="spec-language" name="language"><option value="en-US" lang="en">English</option>'
            '<option value="zh-CN" lang="zh-CN">简体中文</option></select>'
            '<button type="submit" class="secondary">Download specification</button></form>'
        )
        tools = action_menu("Maintenance tools", (("Validate articles", "/validate"), ("Publication manager", "/publications"), ("Trash", "/trash"), ("Diagram diagnostics", "/diagnostics")),
                            controls=spec_download)
        self.page(
            "Workspace",
            f"""<h1>Documentation workspace</h1>
<p class="muted">{esc(self.repo.config["branding"]["name"])}</p>
<div class="toolbar"><a class="button" href="/catalog">Browse articles</a>
<a class="button secondary" href="/create">New article</a>{tools}</div>{cards}""",
        )

    def catalog(self, values):
        if values.get('reset') == '1':
            values = {}
        rows = []
        group_fields = {field: labels[0] for field, labels in PUBLIC_GROUPS.items()}
        group_fields.update(WORKSPACE_GROUPS)
        group = values.get("group")
        if group not in group_fields and group != "none":
            group = self.repo.default_group
        collection_key = hashlib.sha256(str(self.repo.root).encode("utf-8")).hexdigest()
        query = values.get("q", "").casefold().split()
        scanned = list(self.repo.scan())
        owner_names = sorted({meta["owner"] for _, meta, _, error in scanned
                              if not error and isinstance(meta.get("owner"), str) and meta["owner"].strip()},
                             key=str.casefold)
        review = values.get("review")
        flags = assess(scanned) if review in REVIEWS else {}
        for path, meta, body, error in scanned:
            if error:
                continue
            searchable = " ".join(
                str(meta.get(key, ""))
                for key in (
                    "id",
                    "title",
                    "description",
                    "type",
                    "language",
                    "owner",
                    "author",
                    "status",
                    "review_on",
                    *LIST_FIELDS,
                )
            )
            categories = group_values(meta, "categories", self.repo.category_aliases)
            category_text = category_search_text(categories, self.repo.category_aliases)
            searchable = f"{searchable} {path.parent.name} {body} {category_text}".casefold()
            if not all(term in searchable for term in query):
                continue
            if any(
                values.get(key) and values[key] != meta.get(key)
                for key in ("language", "status")
            ):
                continue
            if values.get("owner") and meta.get("owner") != values["owner"]:
                continue
            if review in REVIEWS and review not in flags[path]:
                continue
            rows.append((path, meta))
        sort_options = {
            "title": "Title (A–Z)",
            "title-desc": "Title (Z–A)",
            "number": "Article number (ascending)",
            "number-desc": "Article number (descending)",
            "updated": "Recently updated",
            "updated-oldest": "Least recently updated",
            "review": "Next review date",
            "review-desc": "Latest review date",
        }
        sort = values.get("sort", "title")
        if sort not in sort_options:
            sort = "title"

        def sort_key(row):
            path, meta = row
            if sort.startswith("number"):
                parts = re.split(r"([0-9]+)", path.parent.name.casefold())
                return tuple(int(part) if index % 2 else part for index, part in enumerate(parts))
            if sort.startswith("review"):
                fallback = "9999-12-31" if sort == "review" else ""
                return str(meta.get("review_on") or fallback)
            if sort.startswith("updated"):
                return str(meta.get("updated_on") or "")
            return str(meta.get("title", "")).casefold()

        rows.sort(key=lambda row: row[0])
        rows.sort(key=sort_key, reverse=sort in ("title-desc", "number-desc", "updated", "review-desc"))
        total = len(rows)
        pages = max(1, (total + CATALOG_PAGE_SIZE - 1) // CATALOG_PAGE_SIZE)
        requested = values.get("page", "")
        page = min(pages, max(1, int(requested))) if re.fullmatch(r"[0-9]{1,9}", requested) else 1
        start = (page - 1) * CATALOG_PAGE_SIZE
        rows = rows[start:start + CATALOG_PAGE_SIZE]

        def bulk_check(path):
            key = f"{path.parent.name}/{path.stem}"
            return (f'<input class="catalog-select" type="checkbox" name="edition" value="{esc(key)}" '
                    f'form="bulk-selection" aria-label="Select {esc(path.parent.name)} ({esc(path.stem)})">')

        view = {"table": "table", "maintenance": "maintenance"}.get(values.get("view"), "browse")
        column_labels = {"language": "Language", "type": "Type", "owner": "Owner", "status": "Status",
                         "review_on": "Next review date", "updated_on": "Updated"}
        column_value = values.get("columns", "language,type,owner,status")
        columns = [key for key in dict.fromkeys(column_value.split(",")) if key in column_labels]
        column_value = ",".join(columns) or "none"
        counts = {}
        if view == "maintenance":
            flags = flags or assess(scanned)
            for severity, relative, _ in self.repo.validate():
                if severity in ("Error", "Warning"):
                    counts.setdefault(relative, set()).add(severity)

        def article_link(path, meta):
            return f'<a href="{esc(article_url(path))}">{esc(meta.get("title") or path.stem)}</a>'

        def render_results(items, label):
            if view == "table":
                lines = []
                for path, meta in items:
                    first = f'<div class="catalog-article">{bulk_check(path)} {article_link(path, meta)}<br><small>{esc(path.parent.name)}</small></div>'
                    lines.append([first, *(esc(meta.get(key, "")) for key in columns)])
                return table(["Article", *(column_labels[key] for key in columns)], lines, scroll_label=label)
            cards = []
            for path, meta in items:
                identity = f'{esc(path.parent.name)} · {esc(path.stem)} · {esc(meta.get("type", ""))}'
                owner = esc(meta.get("owner") or "No owner")
                tags = [esc(meta.get("status", "").title())] if isinstance(meta.get("status"), str) else []
                if view == "maintenance":
                    tags.append(review_deadline(meta.get("review_on"), flags[path]))
                    if "translations" in flags[path]:
                        tags.append('<span class="status-chip warning">Translation outdated</span>')
                    relative = path.relative_to(self.repo.root).as_posix()
                    for severity in sorted(counts.get(relative, ())):
                        tags.append(f'<a class="status-chip warning" href="/validate?{esc(urlencode({"severity":severity,"file":relative}))}">{severity}</a>')
                cards.append(f'<li class="result-row">{bulk_check(path)}<div><strong>{article_link(path,meta)}</strong>'
                             f'<div class="result-meta">{identity}</div><div class="result-meta">{owner}'
                             + (" · " + " · ".join(tags) if tags else "") + '</div></div></li>')
            return f'<ul class="catalog-list catalog-lines" aria-label="{esc(label)}">{"".join(cards)}</ul>'

        if not rows:
            results = '<p class="empty-state">No articles match these filters.</p>'
        elif group in group_fields:
            groups = {}
            for item in rows:
                for label in group_values(item[1], group, self.repo.category_aliases) or ("",):
                    groups.setdefault(label.casefold(), (label, []))[1].append(item)
            sections = []
            for key in sorted(groups, key=lambda key: (not key, key)):
                label, members = groups[key]
                heading = label or "Unspecified"
                sections.append(f'<section class="catalog-group"><h2>{esc(heading)}</h2>'
                                f'{render_results(members, heading)}</section>')
            results = "".join(sections)
        else:
            results = render_results(rows, "Catalog results")
        filter_labels = {"language": "Language", "status": "Status", "owner": "Owner", "review": "Maintenance"}
        filters = (
            select("language", "Language", [(lang, lang) for lang in self.repo.config["languages"]], values.get("language"), "All languages")
            + select("status", "Status", [(status, status.title()) for status in STATUSES], values.get("status"), "All statuses")
            + select("owner", "Owner", [(name, name) for name in owner_names], values.get("owner"), "All owners")
            + select("review", "Maintenance", REVIEWS.items(), review, "All articles")
        )
        active = []
        canonical = {**{key: values.get(key, "") for key in ("q", *filter_labels)},
                     "group": group, "sort": sort, "view": view, "columns": column_value}
        for key, title in filter_labels.items():
            if value := values.get(key):
                reset_url = "/catalog?" + urlencode({**canonical, key: "", "page": 1})
                active.append(f'<a class="status-chip" href="{esc(reset_url)}" data-clear-filter="{key}" '
                              f'aria-label="Clear {esc(title)}">{esc(REVIEWS.get(value,value) if key == "review" else value)} ×</a>')
        columns_menu = ""
        if view == "table":
            column_choices = "".join(
                f'<label class="check-inline"><input type="checkbox" data-catalog-column value="{key}"'
                f'{" checked" if key in columns else ""}> {label}</label>' for key, label in column_labels.items())
            columns_menu = f'<details class="toolbar-disclosure"><summary>Columns</summary><div class="inline-options">{column_choices}</div></details>'
        bulk_action = (f'<form id="bulk-selection" class="toolbar" action="/bulk" method="post"'
                       f' data-selection-scope="{esc(urlencode(canonical))}">{self.form_token()}'
                       '<button class="secondary" type="submit">Edit selected metadata</button>'
                       f'<button class="secondary" type="submit" formaction="{PROPOSAL_EXPORT}">Export selected Markdown</button>'
                       '<span role="status"></span></form>' if rows else '')
        navigation = ""
        if pages > 1:
            def page_url(number):
                return esc("/catalog?" + urlencode({**canonical, "page": number}))

            previous = f'<a href="{page_url(page - 1)}" rel="prev">Previous</a>' if page > 1 else ""
            following = f'<a href="{page_url(page + 1)}" rel="next">Next</a>' if page < pages else ""
            numbers = []
            last = 0
            for number in sorted({1, pages, *range(max(1, page - 2), min(pages, page + 2) + 1)}):
                if number > last + 1:
                    numbers.append('<span aria-hidden="true">…</span>')
                if number == page:
                    numbers.append(f'<span aria-current="page" aria-label="Page {page}">{page}</span>')
                else:
                    numbers.append(f'<a href="{page_url(number)}" aria-label="Page {number}">{number}</a>')
                last = number
            preserved = "".join(hidden(key, value) for key, value in canonical.items())
            navigation = (
                f'<nav class="catalog-pagination" aria-label="Catalog pages">'
                f'<span>Page {page} of {pages}</span>'
                f'<div class="catalog-page-links">{previous}{"".join(numbers)}{following}</div>'
                f'<form action="/catalog" method="get" class="catalog-page-jump">{preserved}'
                f'<label>Go to page <input name="page" type="number" min="1" max="{pages}" step="1" '
                f'value="{page}" required></label><button class="secondary">Go</button></form></nav>'
            )
        count = f'{total} {"edition" if total == 1 else "editions"}'
        if pages > 1:
            count = f'{start + 1}–{start + len(rows)} of {count}'
        self.page(
            "Article catalog",
            f"""<h1>Article catalog</h1>
<form id="catalog-filters" class="catalog-controls" data-collection="{collection_key}">
<div class="search-strip">{field("q", "Search articles", values.get("q", ""), kind="search")}<button>Search</button></div>
<div class="catalog-toolbar">
{select("view", "View", [("browse","Browse"),("table","Table"),("maintenance","Maintenance")], view)}
{select("group", "Group by", [("none","None"), *group_fields.items()], group)}
{select("sort", "Sort by", sort_options.items(), sort)}
{hidden("columns",column_value)}{columns_menu}
</div>
<div class="catalog-filter-shell"><details class="toolbar-disclosure catalog-filters"><summary>Filters {f'({len(active)})' if active else ''}</summary>
<div class="grid">{filters}</div><button class="secondary">Apply filters</button></details>
<div class="filter-summary">{"".join(active)}<a href="/catalog?reset=1" data-reset-catalog>Reset filters and view</a></div></div>
</form><div class="results-heading"><p>{count}</p>{bulk_action}
<a href="{PROPOSALS}">Revision proposals</a></div>
<div class="catalog-results">{results}</div>{navigation}""",
        )

    def classification_suggestions(self, rows, *, article_id=None, language=None):
        choices = {name: {} for name in ("owner", *LIST_FIELDS)}
        related = {}
        for label in self.repo.category_aliases.values():
            choices["categories"][clean_category(label).casefold()] = label
        for path, metadata, _ in rows:
            if path.parent.name != article_id and isinstance(title := metadata.get("title"), str):
                related.setdefault(path.parent.name, {})[path.stem] = title
            for name, options in choices.items():
                for label in group_values(metadata, name, self.repo.category_aliases):
                    options.setdefault(label.casefold(), label)
        suggestions = {name: [options[key] for key in sorted(options)] for name, options in choices.items()}
        suggestions["related"] = [
            {
                "value": target,
                "title": f"{target} · {titles.get(language) or next(iter(titles.values()))}",
                "keywords": " ".join(titles.values()),
            }
            for target, titles in related.items()
        ]
        return suggestions

    @staticmethod
    def field_label(key):
        return FIELDS[key]

    def standard_metadata_fields(self, metadata, names, *, form_id="", suggestions=None):
        fields = []
        for name in names:
            label = FIELDS[name]
            value = metadata.get(name, "")
            if suggestions and name in suggestions:
                fields.append(classification_control(name, label, value, suggestions[name],
                              aliases=self.repo.category_aliases if name == "categories" else None,
                              form_id=form_id, single=name == "owner"))
            else:
                fields.append(field(
                    name,
                    label,
                    value,
                    "date" if name == "review_on" else "text",
                    name == "title",
                    form_id=form_id,
                ))
        return "".join(fields)

    def custom_metadata_fields(self, metadata, *, creating=False, form_id=""):
        fields = []
        for name, definition in self.repo.custom_fields.items():
            label = definition.get("label", name)
            value = (
                definition.get("default", "") if creating else metadata.get(name, "")
            )
            form_name = f"custom.{name}"
            fields.append(custom_control(form_name, label, definition["type"], value, form_id=form_id))
        return "".join(fields)

    def submitted_custom_metadata(self, values):
        metadata = {}
        for name, definition in self.repo.custom_fields.items():
            form_name = f"custom.{name}"
            if form_name not in values:
                continue
            value = values[form_name].strip()
            kind = definition["type"]
            if not value:
                metadata[name] = None
            elif kind == "boolean" and value in ("true", "false"):
                metadata[name] = value == "true"
            elif kind == "integer":
                try:
                    if not re.fullmatch(r"[+-]?[0-9]+", value):
                        raise ValueError
                    metadata[name] = int(value, 10)
                except ValueError:
                    raise ValueError(f"{name}: enter a whole number.") from None
            elif kind == "string":
                original = values[form_name]
                if not custom_value_matches(kind, original):
                    raise ValueError(f"{name}: enter a single line of text.")
                metadata[name] = original
            else:
                raise ValueError(f"{name}: select True, False, or Not set.")
        return metadata

    def submitted_metadata(self, values):
        metadata = {key: values.get(key, "").strip() for key in FIELDS}
        for key in CLASSIFICATION_FIELDS:
            metadata[key] = read_classification(values.get(key, ""), label=FIELDS[key],
                                                encoded=key in values and values.get("classification_format") == "json")
        if not metadata["title"] or not metadata["owner"]:
            raise ValueError("Title and owner are required.")
        return metadata

    def normalize_classification(self, metadata, previous):
        for name in LIST_FIELDS:
            if metadata[name] != previous.get(name, []):
                metadata[name] = list(group_values(metadata, name, self.repo.category_aliases))
        if metadata["related"] != previous.get("related", []):
            metadata["related"] = list(dict.fromkeys(metadata["related"]))

    def create_form(self, _):
        rows = [(path, meta, body) for path, meta, body, error in self.repo.scan() if not error]
        languages = select(
            "language",
            "Language",
            [(lang, lang) for lang in self.repo.config["languages"]],
        )
        types = select(
            "type",
            "Template",
            [
                (key, template.get("label", key))
                for key, template in self.repo.templates.items()
            ],
        )
        sources = [
            (
                f"{path.parent.name}/{path.stem}",
                f"{meta.get('title', path.stem)} ({path.parent.name}, {path.stem})",
            )
            for path, meta, body in rows
            if "translation_of" not in meta and not initial_draft(meta, body)
        ]
        translation = select(
            "translation", "Source edition", sources, empty="New article"
        )
        suggestions = self.classification_suggestions(rows, language=self.repo.config["languages"][0])
        details = self.standard_metadata_fields({}, ("title", "owner"), suggestions=suggestions)
        optional = self.standard_metadata_fields(
            {"review_on": suggested_review_date(self.repo)}, ("description", "review_on", *CLASSIFICATION_FIELDS), suggestions=suggestions,
        )
        custom = self.custom_metadata_fields({}, creating=True)
        custom_section = (
            f'<details class="create-section"><summary>Custom metadata</summary>'
            f'<div class="create-fields">{custom}</div></details>'
            if custom else ""
        )
        self.page(
            "New article",
            f"""<div class="create-page">
<nav class="editor-breadcrumb" aria-label="Breadcrumb"><a href="/catalog">Catalog</a>
<span aria-hidden="true">/</span> New article</nav>
<header class="create-heading"><h1>New article</h1>
<p class="muted">Set up a draft, then write the article in the editor.</p></header>
<form class="create-card" method="post" action="/create">
{self.form_token()}
<section class="create-section" aria-labelledby="create-details">
<h2 id="create-details">Article details</h2>
<p class="muted">Title and owner are required.</p>
<div class="create-fields create-basics">{details}</div></section>
<section class="create-section" aria-labelledby="create-edition">
<h2 id="create-edition">Edition</h2>
<div class="create-fields">{languages}{types}
<div class="create-source">{translation}<p class="muted">Choose a source edition only when creating a translation.</p></div>
</div></section>
<details class="create-section"><summary>Additional details</summary>
<div class="create-fields">{optional}</div></details>
{custom_section}
<footer class="create-actions"><a class="button secondary" href="/catalog">Cancel</a>
<button type="submit">Create draft</button></footer></form></div>""",
        )

    def create(self, values):
        metadata = self.submitted_metadata(values)
        validate_review_deadline(metadata["review_on"])
        self.normalize_classification(metadata, {})
        metadata.update(self.submitted_custom_metadata(values))
        metadata.update(
            language=values.get("language", ""), type=values.get("type", "")
        )
        path = self.repo.create(metadata, values.get("translation", ""))
        self.redirect(article_url(path, "edit"))

    def path_from(self, values):
        return self.repo.article_path(values.get("id", ""), values.get("language", ""))

    def font_css(self, _):
        css, _ = web_fonts(self.repo, lambda name: f"/font?name={name}")
        self.send_content(css, content_type="text/css; charset=utf-8")

    def font_file(self, values):
        _, assets = web_fonts(self.repo, lambda name: name)
        data = assets.get(values.get("name", ""))
        if data is None:
            self.send_error(404)
        else:
            self.send_content(data, content_type="font/ttf")

    def article(self, values):
        path = self.path_from(values)
        editions = [
            f'<a class="button secondary" href="{esc(article_url(other))}">{esc(other.stem)}</a>'
            for other in sorted(path.parent.glob("*.md"))
            if other != path
        ]
        metadata, body = load_article(path)
        target = f'/manage?{urlencode({"id": path.parent.name})}&action='
        actions = [("Revision history", article_url(path, "history"))]
        if metadata.get("status") != "retired":
            actions.extend((("Record review", article_url(path, "review")), ("Retire article", target + "retire")))
        actions.append(("Assign next article ID", target + "reassign"))
        menu = action_menu("Manage article", actions, (("Move to trash", target + "trash"),))
        review = metadata.get("_kbforge_last_review")
        review_note = ""
        if metadata.get("status") != "retired":
            last = "No review recorded"
            if isinstance(review, dict) and isinstance(outcome := review.get("outcome"), str) and outcome in OUTCOMES:
                last = f'{esc(display_date(review.get("at")))} · {esc(OUTCOMES[outcome])}'
            review_note = (f'<dl class="article-review document-control no-print"><div><dt>Last completed review</dt><dd>{last}</dd></div>'
                           f'<div><dt>Next review</dt><dd>{review_deadline(metadata.get("review_on"))}</dd></div></dl>')
        alternates = f'<div class="actions article-editions">{"".join(editions)}</div>' if editions else ""
        original = original_mode(self.repo, metadata)
        original_download = (
            action_menu("Download", [("Original PDF", article_url(path, "pdf") + "&download=1")])
            if original else ""
        )
        trigger, panel = chat.article_controls(self, path, metadata, body)
        self.page(
            "Article",
            f"""<div class="toolbar no-print" aria-label="Article actions">
<a class="button secondary" href="{esc(article_url(path, 'edit'))}">Edit</a>
<a class="button" href="{esc(article_url(path, 'publish'))}">Publish</a>
{trigger}{original_download}{menu}{alternates}</div>{panel}
{branded_article(self.repo, path, article=(metadata, body), document_detail=review_note, show_original_link=not original, citable=chat.review_enabled(self))}""",
            publication=True,
        )

    def edit_form(self, values):
        path = self.path_from(values)
        data = path.read_bytes()
        fingerprint = hashlib.sha256(data).hexdigest()
        metadata, body = parse_article(data.decode("utf-8"))
        draft_key = hashlib.sha256(str(path).encode("utf-8")).hexdigest()
        form_id = "article-editor"
        status = select(
            "status",
            "Status",
            [(item, item.title()) for item in STATUSES],
            metadata.get("status"),
            form_id=form_id,
        )
        types = select(
            "type",
            "Document type",
            [
                (key, value.get("label", key))
                for key, value in self.repo.templates.items()
            ],
            metadata.get("type"),
            form_id=form_id,
        )
        translation = ""
        if metadata.get("translation_of"):
            translation = field(
                "source_revision",
                "Source revision used",
                metadata.get("source_revision", ""),
                "number",
                True,
                form_id=form_id,
            )
        assets = "".join(
            f'<li data-asset="{esc(file.name)}"><code>{esc(file.name)}</code></li>'
            for file in sorted(self.repo.path("articles", path.parent.name, "assets").glob("*"))
            if ASSET.fullmatch(file.name) and file.is_file() and not file.is_symlink()
        )
        suggestions = self.classification_suggestions(
            ((candidate, meta, body) for candidate, meta, body, error in self.repo.scan() if not error),
            article_id=path.parent.name, language=path.stem,
        )
        basics = self.standard_metadata_fields(
            metadata, ("title", "description", "owner", "review_on"),
            form_id=form_id, suggestions=suggestions,
        )
        source_fields = (
            field("author", "Credited author", metadata.get("author", ""), form_id=form_id)
            + field("source_revision_date", "Confirmed source revision date",
                    metadata.get("source_revision_date", ""), form_id=form_id)
            + field("original_pdf", "Original PDF asset", metadata.get("original_pdf", ""), form_id=form_id)
            + f'<label>Cover note<textarea name="cover_note" form="{form_id}" maxlength="2000">'
              f'{esc(metadata.get("cover_note", ""))}</textarea></label>'
        )
        classification = self.standard_metadata_fields(
            metadata, CLASSIFICATION_FIELDS, form_id=form_id, suggestions=suggestions,
        )
        custom = self.custom_metadata_fields(metadata, form_id=form_id)
        custom_section = (
            f'<details class="editor-card"><summary>Custom metadata</summary>'
            f'<div class="editor-fields">{custom}</div></details>'
            if custom
            else ""
        )
        note_placeholder = ("Required for changes" if self.repo.config.get("workspace", {}).get("require_revision_note") is True
                            else "Optional summary")
        self.page(
            "Edit article",
            f'''<div class="editor-breadcrumb"><a href="/catalog">Catalog</a><span aria-hidden="true">/</span> Edit article</div>
<header class="editor-heading">
<div><h1>{esc(metadata.get("title") or path.parent.name)}</h1>
<p><span class="editor-id">{esc(path.parent.name)}</span><span>{esc(path.stem)}</span>
<span>Revision {esc(metadata.get("revision", ""))}</span></p></div>
<div class="editor-actions">
<span id="editor-save-state" role="status"></span>
<a class="button secondary" href="{esc(article_url(path))}" target="_blank" rel="noopener">View article<span class="visually-hidden"> (opens in a new tab)</span></a>
<button id="editor-save" type="submit" form="{form_id}">Save changes</button>
</div></header>
<p id="editor-save-error" role="alert" hidden></p>
<p id="recovery-storage-status" class="muted" role="status" hidden></p>
<div id="recovery-safeguard" class="actions" hidden>
<button type="button" id="recovery-download" class="secondary">Download recovery copy</button>
<a href="{esc(article_url(path, 'edit'))}" target="_blank" rel="noopener">Open latest editor in a new tab</a>
</div>
<section class="editor-card editor-recovery" id="editor-recovery" aria-labelledby="recovery-title" hidden>
<h2 id="recovery-title">Recover unsaved edits</h2>
<label>Saved draft <select id="recovery-drafts"></select></label>
<p id="recovery-note" role="status"></p>
<div class="actions">
<button type="button" id="recovery-restore">Restore in editor</button>
<button type="button" class="button secondary" id="recovery-discard">Discard this copy</button>
</div>
<details id="recovery-review" hidden><summary>Review draft contents</summary>
<label>Draft Markdown<textarea id="recovery-body" readonly></textarea></label>
<dl id="recovery-fields"></dl></details>
</section>
<div class="editor-layout">
<form id="{form_id}" method="post" action="{esc(article_url(path, "edit"))}"
data-preview="{esc(article_url(path, "preview"))}" data-draft-key="{draft_key}"
data-article-id="{esc(path.parent.name)}" data-language="{esc(path.stem)}" data-revision="{esc(metadata.get("revision", ""))}">
{self.form_token()}<input type="hidden" name="fingerprint" value="{fingerprint}">
<section class="editor-card editor-composer" aria-labelledby="editor-content-title">
<div class="editor-card-header">
<h2 id="editor-content-title">Content</h2>
<div class="editor-modes" id="editor-modes" role="group" aria-label="Editor view" hidden>
<button type="button" data-mode="write" aria-controls="article-markdown" aria-pressed="true">Write</button>
<button type="button" data-mode="split" aria-controls="article-markdown editor-preview" aria-pressed="false">Split</button>
<button type="button" data-mode="preview" aria-controls="editor-preview" aria-pressed="false">Preview</button>
</div></div>
<div class="editor-tools">
<div id="markdown-tools" role="group" aria-label="Markdown formatting" hidden>
<button type="button" data-format="heading">Heading</button>
<button type="button" data-format="bold"><strong>Bold</strong></button>
<button type="button" data-format="italic"><em>Italic</em></button>
<button type="button" data-format="list">List</button>
<button type="button" data-format="link">Link</button>
<button type="button" data-format="mermaid">Mermaid</button>
</div>
<a href="#image-drawer" id="open-image-drawer">Images</a>
</div>
<details class="markdown-guide" id="markdown-guide">
<summary>Markdown guide</summary>
<p>Use the toolbar to insert formatting. Open Preview to see how your article will look.</p>
<dl>
<dt>Section heading</dt><dd><code>## Steps</code></dd>
<dt>Bold and italics</dt><dd><code>**Important**</code> and <code>*optional*</code></dd>
<dt>List items</dt><dd><code>- An item</code> or <code>1. A numbered step</code></dd>
<dt>Link</dt><dd><code>[Link text](https://example.com)</code></dd>
<dt>Image and SVG</dt><dd>Use Images to attach a file and set its width.<br>
<code>![Cabinet](assets/cabinet.svg){{width=70%}}</code></dd>
<dt>Mermaid workflow</dt><dd><pre><code>{MERMAID_EXAMPLE}</code></pre></dd>
<dt>Table</dt><dd><pre><code>| Check | Result |
| --- | --- |
| Power | On |</code></pre></dd>
</dl>
</details>
<div class="editor-panes" data-mode="write">
<div class="editor-source">
<label for="article-markdown">Markdown</label>
<textarea id="article-markdown" name="body" spellcheck="true">
{esc(body.removeprefix(chr(10)))}</textarea>
</div>
<section id="editor-preview" class="editor-preview" aria-labelledby="editor-preview-title" hidden>
<h3 id="editor-preview-title">Preview</h3>
<div id="editor-preview-status" role="status"></div>
<div id="editor-preview-content"></div>
</section></div>
<footer class="editor-status" id="editor-line-count" hidden></footer>
</section></form>
<aside class="editor-sidebar" aria-label="Article settings and images">
<details class="editor-card" id="editor-revision"><summary>Revision details</summary>
<div class="editor-fields">
<label>Revision note <textarea name="change_summary" rows="3" maxlength="240" form="{form_id}" placeholder="{note_placeholder}"></textarea></label>
<label>Changed by <input name="changed_by" maxlength="120" form="{form_id}" placeholder="Optional attribution"></label>
</div></details>
<details class="editor-card editor-details" open><summary>Article details</summary>
<div class="editor-fields">{basics}{types}{status}{translation}</div></details>
<details class="editor-card"><summary>Source details</summary><div class="editor-fields">{source_fields}</div></details>
<details class="editor-card"><summary>Classification</summary>
<div class="editor-fields">{classification}</div></details>
{custom_section}
<details class="editor-card" id="image-drawer"><summary>Images</summary>
<form class="editor-images" id="image-upload" method="post" action="{esc(article_url(path, "image"))}">
{self.form_token()}
<label class="editor-image-picker">Choose images
<input id="image-file" type="file" accept="image/png,image/jpeg,image/gif,image/webp,image/svg+xml,.svg" multiple></label>
<p class="editor-help">You can also drop files here or paste an image into the Markdown editor.</p>
<div id="image-queue"></div>
<div class="grid">
<label>Image width<input name="width" pattern="(?:[1-9][0-9]{{0,3}}|10000)(?:px)?|(?:[1-9][0-9]?|100)%" title="Use 1% to 100% or 1px to 10000px." placeholder="200px or 60%"></label>
<label>Indentation for list images (spaces)<input name="indent" type="number" min="0" max="24" placeholder="Automatic"></label>
</div>
<button type="submit" class="button secondary">Insert images</button>
<p id="upload-error" role="status"></p>
<noscript><p>Enable JavaScript to attach images through this form.</p></noscript>
<div class="editor-assets"><h3>Attached files</h3>
<p id="image-empty" class="editor-help"{' hidden' if assets else ''}>No images attached yet.</p>
<label id="reuse-alt-label"{'' if assets else ' hidden'}>Alternative text for reused image
<input name="reuse_alt" placeholder="Describe what the image shows"></label>
<ul id="image-library">{assets}</ul></div></form></details>
</aside></div>''',
            editor=True,
        )

    def preview(self, values):
        path = self.path_from(values)
        if not path.is_file():
            raise ValueError("Open an existing article to preview its Markdown.")
        metadata, _ = load_article(path)
        self.send_content(branded_article(self.repo, path, article=(metadata, values.get("body", ""))))

    def edit(self, values):
        """Reject stale editor tabs so a save cannot silently overwrite a newer edit."""
        path = self.path_from(values)
        with self.server.write_lock, id_operation(self.repo):
            data = path.read_bytes()
            if hashlib.sha256(data).hexdigest() != values.get(
                "fingerprint"
            ):
                raise ValueError(
                    "The file changed since you opened it. Reload the editor to review your recovery copy against the saved edition."
                )
            metadata, body = parse_article(data.decode("utf-8"))
            updates = self.submitted_metadata(values)
            remove = set()
            for key in ("author", "source_revision_date", "cover_note", "original_pdf"):
                if key not in values:
                    continue
                value = values[key].strip()
                if not value:
                    if key in metadata:
                        remove.add(key)
                elif key == "source_revision_date" and not valid_source_date(value):
                    raise ValueError("Use YYYY, YYYY-MM, or YYYY-MM-DD for the confirmed source revision date.")
                elif len(value) > 2000:
                    raise ValueError(f"Keep {key} within 2000 characters.")
                else:
                    updates[key] = value
            if updates["title"] != metadata.get("title") and metadata.get("title"):
                updates.setdefault("legacy_title", metadata.get("legacy_title") or metadata["title"])
            validate_review_deadline(updates["review_on"], previous=metadata.get("review_on"))
            self.normalize_classification(updates, metadata)
            if (
                values.get("status") not in STATUSES
                or values.get("type") not in self.repo.templates
            ):
                raise ValueError("Select a valid status and document type.")
            updates.update(status=values["status"], type=values["type"])
            if metadata.get("translation_of"):
                revision = int(values.get("source_revision", ""))
                source, _ = load_article(
                    self.repo.article_path(path.parent.name, metadata["translation_of"])
                )
                if not 1 <= revision <= source["revision"]:
                    raise ValueError(
                        "Choose a source revision from 1 through the current source revision."
                    )
                updates["source_revision"] = revision
            new_body = values.get("body", "").replace("\r\n", "\n").replace("\r", "\n")
            if body.startswith("\n"):
                new_body = "\n" + new_body
            updates = {
                key: value for key, value in updates.items()
                if key in metadata or value not in ("", [])
            }
            changed = bool(remove) or body != new_body or any(
                metadata.get(key) != value for key, value in updates.items()
            )
            for name, value in self.submitted_custom_metadata(values).items():
                if value is None:
                    if name in metadata:
                        changed = True
                        del metadata[name]
                elif (
                    metadata.get(name) != value
                    or type(metadata.get(name)) is not type(value)
                ):
                    changed = True
                    metadata[name] = value
            if changed:
                first = initial_draft(metadata, body)
                summary = values.get("change_summary", "").strip()[:240]
                if self.repo.config.get("workspace", {}).get("require_revision_note") is True and not summary:
                    raise ValueError("Enter a revision note before saving these changes.")
                summary = summary or f"Edited {path.stem}"
                attribution = values.get("changed_by", "").strip()[:120]
                recovery = nullcontext() if first else snapshot(
                    self.repo, path.parent.name, summary, attribution=attribution
                )
                with recovery:
                    if path.read_bytes() != data:
                        raise ValueError("The file changed while this edit was being saved. Reload the editor.")
                    record_article_edit(metadata, body)
                    for key in remove:
                        metadata.pop(key)
                    save_article(path, {**metadata, **updates}, new_body, raw_body=True)
        location = article_url(path)
        if self.headers.get("Accept") == "text/plain":
            self.send_content(location, content_type=PLAIN_TEXT)
        else:
            self.redirect(location)

    def upload(self, values):
        """Store an image and return its reference or append it in legacy mode."""
        path = self.path_from(values)
        alt = " ".join(values.get("alt", "").split())
        if not alt:
            raise ValueError("Describe the image for readers.")
        alt = alt.replace("\\", "\\\\").replace("[", "\\[").replace("]", "\\]")
        width = values.get("width", "").strip()
        attributes = ""
        if width:
            # Older clients send a bare number for percentages.
            if re.fullmatch(r"[0-9]+", width):
                width += "%"
            attributes = f'{{width={image_width(["", [], [["width", width]]])}}}'
        with self.server.write_lock, id_operation(self.repo):
            metadata, body = load_article(path)
            encoded = values.get("image", "")
            padding = "=" * (-len(encoded) % 4)
            image = base64.b64decode(encoded + padding, altchars=b"-_", validate=True)
            with snapshot(self.repo, path.parent.name, f"Attached an image to {path.stem}", kind="asset"):
                relative = self.repo.store_image(
                    path.parent.name, values.get("filename", ""), image
                )
                markdown = f"![{alt}]({relative}){attributes}"
                if values.get("insert") == "draft":
                    self.send_content(
                        json.dumps({"markdown": markdown, "name": Path(relative).name}),
                        content_type="application/json",
                    )
                    return
                try:
                    record_article_edit(metadata, body)
                    separator = "" if body.endswith("\n\n") else "\n" if body.endswith("\n") else "\n\n"
                    save_article(path, metadata, body + separator + markdown + "\n", raw_body=True)
                except BaseException:
                    (path.parent / relative).unlink(missing_ok=True)
                    raise
        self.redirect(article_url(path, "edit"))

    def validation(self, values):
        if values.get("knowledge") == "1":
            report = knowledge_report(self.repo)
            summary = [["Articles", report["total_articles"]]]
            for field in ("editions", "published_languages", "published_coverage"):
                summary.extend([f"{field.replace('_', ' ')} · {name.replace('_', ' ')}", count]
                               for name, count in report[field].items())
            rows = [[kind, level, esc(item["path"]), esc(item["message"])]
                    for kind in ("validation", "advisory")
                    for level, items in report[kind].items() for item in items]
            self.page("Knowledge readiness", '<h1>Knowledge readiness</h1><a href="/validate">Validation</a>'
                      '<p>Advisories do not block publication. Coverage counts published editions.</p>'
                      + table(["Measure", "Count"], [[esc(k), str(v)] for k, v in summary])
                      + table(["Source", "Severity", "File", "Suggested correction"], rows))
            return
        levels = ("Error", "Warning", "Info")
        severity = values.get("severity", "")
        if severity not in levels:
            severity = ""
        findings = sorted(self.repo.validate(), key=lambda finding: (levels.index(finding[0]), finding[1]))
        counts = {level: 0 for level in levels}
        rows = []
        edit_links = {}
        for level, relative, message in findings:
            counts[level] += 1
            if (severity and level != severity) or (values.get("file") and relative != values["file"]):
                continue
            if relative not in edit_links:
                parts = Path(relative).parts
                link = ""
                if len(parts) == 3 and parts[0] == "articles" and parts[2].endswith(".md"):
                    try:
                        path = self.repo.article_path(parts[1], Path(parts[2]).stem)
                        load_article(path)
                        link = f'<a href="{esc(article_url(path, "edit"))}">Edit article</a>'
                    except (OSError, ValueError):
                        pass
                edit_links[relative] = link
            rows.append([esc(level), esc(relative), esc(message), edit_links[relative]])
        severity_filter = select(
            "severity", "Severity", [(level, f"{level} ({counts[level]})") for level in levels],
            severity, "All findings",
        )
        content = (
            table(["Severity", "File", "Suggested correction", "Action"], rows)
            if rows
            else "<p>No matching findings.</p>" if findings else "<p>No findings.</p>"
        )
        self.page(
            "Validation",
            f'<h1>Validation</h1><a href="/validate?knowledge=1">Knowledge readiness</a><form class="validation-filter">{severity_filter}'
            f'<button type="submit">Apply filter</button></form>{content}',
        )

    def pdf(self, values):
        path = self.path_from(values)
        article = load_article(path)
        filename = pdf_filename(path.parent.name, article[0].get("title"))
        mode = "attachment" if values.get("download") == "1" else "inline"
        self.send_content(
            export_pdf(self.repo, path, article=article),
            content_type="application/pdf",
            disposition=f"{mode}; filename=\"{path.parent.name}.pdf\"; filename*=UTF-8''{quote(filename, safe='')}",
        )

    def download_package(self, values):
        article_id = values.get("id", "")
        include_pdfs = values.get("pdfs") == "1"
        with TemporaryFile() as output:
            with self.server.write_lock:
                write_packages(self.repo, output, article_id=article_id, include_pdfs=include_pdfs)
            size = output.tell()
            output.seek(0)
            suffix = "-with-pdfs" if include_pdfs else ""
            self.content_headers(200, "application/zip", size, f'attachment; filename="{article_id}{suffix}.zip"')
            try:
                shutil.copyfileobj(output, self.wfile)
            except ConnectionError:
                pass

    def publish(self, values):
        path = self.path_from(values)
        article = load_article(path)
        original = original_mode(self.repo, article[0])
        url = article_url(path, "pdf")
        package = article_url(path, "package")
        pdf_link = ""
        downloads = [("Download Markdown package", package)]
        dependency_help = ""
        if original or pdf_available():
            if not original:
                pdf_link = (f'<a class="button" href="{esc(url)}" target="_blank" rel="noopener">Open branded PDF '
                            '<span aria-hidden="true">↗</span><span class="visually-hidden"> (opens in a new tab)</span></a>')
            downloads = [("Original PDF" if original else "Download PDF", url + "&download=1"), *downloads,
                         ("Download Markdown and PDFs", package + "&pdfs=1")]
        else:
            dependency_help = '<p class="muted">Install <code>requirements-pdf.txt</code> and restart KB Forge to enable PDFs.</p>'
        self.page("Publish article", f'''<div class="toolbar no-print">
<a class="button secondary" href="{esc(article_url(path))}">Back to article</a>
{pdf_link}{action_menu("Download", downloads)}</div>{dependency_help}
{branded_article(self.repo, path, article=article, show_original_link=not original)}''', publication=True)


def main(argv=None):
    import threading

    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] in (["--supervised"], ["--supervised-rollback"]):
        return launcher_cli(argv[1:], rollback=argv[0] == "--supervised-rollback")
    if argv[:1] == ["network"] and argv[1:2] in (["serve"], ["status"], ["--help"], ["-h"]):
        from .network import main as network_main

        return network_main(argv[1:])
    if argv[:1] == ["inventory-migration"]:
        from .inventory_migration import main as inventory_migration_main

        return inventory_migration_main(argv[1:])
    if argv[:1] == ["source-catalog"]:
        from .source_catalog import main as source_catalog_main

        return source_catalog_main(argv[1:])
    if argv[:1] == ["transfer"]:
        from .transfer import main as transfer_main

        return transfer_main(argv[1:])
    parser = argparse.ArgumentParser(
        description="Open a portable KB Forge collection.",
        epilog="See python -m kbforge source-catalog --help for local document search, "
               "python -m kbforge inventory-migration --help for local migration, or "
               "python -m kbforge network --help for optional read-only network access.",
    )
    parser.add_argument(
        "collection", nargs="?", type=Path, help="Path to the collection directory"
    )
    parser.add_argument("--port", type=int, default=8765)
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument("--collections", action="store_true", help="Open the local collection manager")
    actions.add_argument(
        "--allow-anonymous-workspace", metavar="LAN_IP",
        help="Serve the full workspace on this assigned IP over HTTP without sign-in",
    )
    actions.add_argument(
        "--knowledge-report", action="store_true", help="Print local knowledge readiness as JSON and exit"
    )
    actions.add_argument(
        "--validate", action="store_true", help="Validate the collection and exit"
    )
    actions.add_argument(
        "--recover-article-update", action="store_true",
        help="Roll back an interrupted revision restoration or bulk edit after stopping the workspace",
    )
    actions.add_argument("--export-pdf", nargs=2, metavar=("ID", "LANGUAGE"))
    actions.add_argument(
        "--export-pdfs",
        action="store_true",
        help="Export every published edition as a branded PDF in one folder",
    )
    actions.add_argument("--export-package", metavar="ID", help="Export an article's Markdown editions and images to a ZIP")
    actions.add_argument("--export-packages", action="store_true", help="Export all articles as Markdown packages in one ZIP")
    parser.add_argument("--with-pdfs", action="store_true", help="Include branded PDFs in a Markdown export")
    actions.add_argument(
        "--init", action="store_true", help="Create a blank collection"
    )
    actions.add_argument(
        "--export-site",
        action="store_true",
        help="Export published articles as a static site with branded PDFs",
    )
    parser.add_argument(
        "--html-only",
        action="store_true",
        help="Omit PDFs when exporting or publishing a site",
    )
    parser.add_argument(
        "--include-api", action="store_true", help="Include the published documentation JSON API in a site export"
    )
    actions.add_argument(
        "--publish-site",
        metavar="NAME",
        help="Preview publishing to a named destination",
    )
    actions.add_argument(
        "--rollback-site",
        metavar="NAME",
        help="Preview restoring a previous site release",
    )
    actions.add_argument(
        "--clone-site",
        metavar="DIRECTORY",
        type=Path,
        help="Clone an editable collection from a shared publishing location",
    )
    actions.add_argument(
        "--push-site",
        metavar="DIRECTORY",
        type=Path,
        help="Preview merging changes into a shared publishing location",
    )
    actions.add_argument(
        "--copy-site",
        metavar="NAME",
        help="Copy a destination's live site to a new folder",
    )
    parser.add_argument(
        "--apply", action="store_true", help="Apply a site publish or rollback"
    )
    parser.add_argument(
        "--release", metavar="ID", help="Choose a specific release for --rollback-site"
    )
    parser.add_argument("--name", help="Collection name for --init")
    parser.add_argument("--prefix", default="KB", help="ID prefix for --init")
    parser.add_argument("--digits", type=int, default=5, help="ID digits for --init")
    parser.add_argument("--language", default="en-US", help="Language for --init")
    parser.add_argument(
        "--output", type=Path, help="Output file or folder for export or backup"
    )
    actions.add_argument(
        "--export-theme", type=Path, metavar="ZIP", help="Export branding and layout"
    )
    actions.add_argument(
        "--import-theme", type=Path, metavar="ZIP", help="Apply branding and layout"
    )
    actions.add_argument(
        "--renumber",
        nargs=2,
        metavar=("OLD_ID", "NEW_ID"),
        help="Preview an article ID migration",
    )
    actions.add_argument(
        "--renumber-all",
        nargs=2,
        metavar=("PREFIX", "DIGITS"),
        help="Preview a new identifier prefix and digit width for all articles",
    )
    parser.add_argument(
        "--separator", choices=("-", "_"), help="Set the separator for --renumber-all"
    )
    parser.add_argument(
        "--force", action="store_true", help="Apply a previewed article migration"
    )
    actions.add_argument(
        "--import-package",
        type=Path,
        metavar="DIRECTORY",
        help="Import an article package",
    )
    actions.add_argument("--import-article", type=Path, metavar="SOURCE",
                         help="Preview importing Markdown, a ZIP, or an article directory")
    actions.add_argument("--authoring-spec", action="store_true",
                         help="Print the collection authoring specification in Markdown")
    parser.add_argument("--spec-language", choices=("en-US", "zh-CN"), default="en-US")
    actions.add_argument("--diagram-status", action="store_true",
                         help="Check optional local diagram rendering and PDF dependencies")
    parser.add_argument("--import-source", metavar="ID", help="Select one source article in an exported ZIP")
    parser.add_argument("--preserve-import-id", action="store_true", help="Preserve the imported article ID")
    parser.add_argument("--update-import-id", metavar="ID", help="Update this existing ID")
    parser.add_argument("--import-separately", action="store_true", help="Confirm a separate import despite duplicate findings")
    actions.add_argument(
        "--migrate",
        metavar="NAME",
        choices=sorted(MIGRATIONS),
        help="Preview an article standards migration",
    )
    actions.add_argument(
        "--update", action="store_true", help="Update this Git checkout"
    )
    actions.add_argument(
        "--backup-collection", action="store_true", help="Archive the entire collection"
    )
    actions.add_argument(
        "--backup-all-collections",
        action="store_true",
        help="Archive all collections directly inside the given parent directory",
    )
    actions.add_argument(
        "--run-scheduled-backup",
        action="store_true",
        help="Run the collection's scheduled backup if due",
    )
    parser.add_argument("--author", help="Author value for the author migration")
    args = parser.parse_args(argv)
    package_export = args.export_package is not None or args.export_packages
    if args.with_pdfs and not package_export:
        parser.error("--with-pdfs requires --export-package or --export-packages.")
    if args.include_api and not (args.export_site or args.publish_site or args.push_site):
        parser.error("--include-api requires --export-site, --publish-site, or --push-site.")
    if args.html_only and not (args.export_site or args.publish_site or args.push_site):
        parser.error(
            "--html-only requires --export-site, --publish-site, or --push-site."
        )
    if args.apply and not (args.publish_site or args.rollback_site or args.push_site or args.import_article):
        parser.error(
            "--apply requires --publish-site, --rollback-site, --push-site, or --import-article."
        )
    if (args.import_source or args.preserve_import_id or args.update_import_id) and not args.import_article:
        parser.error("Import options require --import-article.")
    if args.import_separately and not (args.import_article or args.import_package):
        parser.error("--import-separately requires an import command.")
    if args.preserve_import_id and args.update_import_id:
        parser.error("Choose either --preserve-import-id or --update-import-id.")
    if args.release and not args.rollback_site:
        parser.error("--release requires --rollback-site.")
    if args.force and not (args.renumber or args.renumber_all or args.migrate):
        parser.error("--force requires --renumber, --renumber-all, or --migrate.")
    if args.separator is not None and not args.renumber_all:
        parser.error("--separator requires --renumber-all.")
    if (args.author is not None) != (args.migrate == "author"):
        parser.error("--migrate author requires --author, and vice versa.")
    backup = args.backup_collection or args.backup_all_collections
    if bool(
        args.export_pdf
        or args.export_pdfs
        or args.export_site
        or package_export
        or args.clone_site
        or args.copy_site
        or backup
    ) != bool(args.output):
        parser.error(
            "--output is required for export, site cloning, and manual backups."
        )
    if args.update or args.clone_site or args.diagram_status:
        if args.collection is not None:
            parser.error("--update, --clone-site, and --diagram-status take no collection path.")
    defaults = vars(parser.parse_args([]))
    resume_collection = args.collection is None and all(
        value == defaults[key] for key, value in vars(args).items() if key != "port"
    )
    if (args.collection is None and not args.collections and not resume_collection
            and not (args.update or args.clone_site or args.diagram_status)):
        parser.error(
            "Provide a collection directory (or a parent for --backup-all-collections)."
        )
    if not (
        args.update
        or args.authoring_spec
        or args.diagram_status
        or backup
        or args.init
        or args.export_theme
        or (package_export and not args.with_pdfs)
        or args.import_theme
        or args.recover_article_update
        or args.renumber
        or args.renumber_all
        or args.migrate
        or args.rollback_site
        or args.clone_site
        or args.copy_site
        or args.run_scheduled_backup
        or (args.publish_site and not args.apply)
        or (args.push_site and not args.apply)
    ) and not shutil.which("pandoc"):
        parser.error("Pandoc is required and must be on PATH.")
    try:
        if args.diagram_status:
            for label, value in diagram_status(smoke=True).items():
                print(f"{label}: {value}")
            return 0
        if args.clone_site:
            release = clone_site(args.clone_site, args.output)
            print(f"Cloned editable source at {release}. Open collection {args.output}")
            return 0
        if args.update:
            result = update_checkout()
            if result:
                before, after = result
                print(
                    f"Updated KB Forge from {before} to {after}. Restart any running instance."
                )
            else:
                print("No newer stable release is available on this upstream.")
            return 0
        if backup:
            count = backup_collections(
                args.collection,
                args.output,
                all_collections=args.backup_all_collections,
            )
            label = "collection" if count == 1 else "collections"
            print(f"Backed up {count} {label} to {args.output}")
            return 0
        if args.init:
            initialize_collection(
                args.collection,
                args.name if args.name is not None else args.collection.resolve().name,
                args.prefix,
                args.digits,
                args.language,
            )
            print(f"Created {args.collection}")
            return 0
        repo = Repository(args.collection) if args.collection is not None else None
        if resume_collection:
            repo = CollectionWorkspaces(Handler, scope=os.environ.get("KBFORGE_COLLECTION_SCOPE")).last_collection()
        if args.recover_article_update:
            recovered = recover_article_update(repo)
            print("Interrupted article change rolled back." if recovered else "No article recovery is pending.")
            return 0
        if repo:
            require_clean(repo.path("registry"))
        if args.authoring_spec:
            print(authoring_spec(repo, args.spec_language), end="")
            return 0
        if args.import_article:
            sources = load_sources(args.import_article)
            key = args.import_source or (next(iter(sources)) if len(sources) == 1 else "")
            if key not in sources:
                raise ValueError("Select a source with --import-source from: " + ", ".join(sources))
            mode = "update" if args.update_import_id else "preserve" if args.preserve_import_id else "new"
            options = {"mode": mode, "target": args.update_import_id or ""}
            with TemporaryDirectory(prefix="kbforge-import-preview-") as staging:
                plan = inspect_import(repo, sources[key], Path(staging), **options)
            for severity, path, message in plan.findings:
                print(f"{severity}\\t{path}\\t{message}")
            for article_id, reasons in plan.duplicates:
                print(f"Possible duplicate {article_id}: {', '.join(reasons)}")
            print(f"Proposed ID: {plan.article_id}")
            if not args.apply:
                return 0 if plan.permitted(args.import_separately) else 1
            plan = install_import(repo, sources[key], expected=plan.signature,
                                  expected_destination=plan.destination_fingerprint,
                                  separate=args.import_separately, **options)
            print(f"{'Unchanged' if plan.unchanged else 'Imported'} {plan.article_id}")
            return 0
        if args.push_site:
            target, release, changes, renumbered, refresh = push_site(
                repo, args.push_site, include_pdfs=not args.html_only,
                include_api=args.include_api, apply=args.apply
            )
            for old, new in renumbered:
                print(f"Incoming article ID {old} → {new}")
            for line in change_lines(changes):
                print(line)
            if release:
                print(f"Published {release}. Open {target / 'index.html'}")
                if refresh:
                    print(
                        "Clone the merged source into a fresh folder before your next push."
                    )
            else:
                print("Preview only. Add --apply to merge and publish.")
            return 0
        if args.run_scheduled_backup:
            schedule = backup_schedule(repo)
            if schedule is None:
                raise ValueError(
                    "Configure scheduled_backup before running the schedule."
                )
            output = run_scheduled_backup(repo, schedule)
            print(output if output else "No scheduled backup is due.")
            return 0
        if args.publish_site:
            target, release, changes = publish_site(
                repo,
                args.publish_site,
                include_pdfs=not args.html_only,
                include_api=args.include_api,
                apply=args.apply,
            )
            print(f"Destination: {target}")
            for line in change_lines(changes):
                print(line)
            if release:
                print(f"Published {release}. Open {target / 'index.html'}")
            else:
                if not changes:
                    print("No article-edition changes.")
                print("Preview only. Add --apply to build and publish.")
            return 0
        if args.rollback_site:
            target, current, chosen = rollback_site(
                repo, args.rollback_site, release_id=args.release, apply=args.apply
            )
            print(f"{target}: {current} → {chosen}")
            print(
                "Active release updated."
                if args.apply
                else "Preview only. Add --apply to switch."
            )
            return 0
        if args.copy_site:
            release = copy_site(repo, args.copy_site, args.output)
            print(f"Copied {release}. Open {args.output / 'index.html'}")
            return 0
        if args.migrate:
            paths = migrate_articles(repo, args.migrate, args.author, force=args.force)
            for path in paths:
                print(path.relative_to(repo.root))
            if args.force:
                print(f"Migrated {len(paths)} article editions.")
            else:
                print(
                    f"Preview only: {len(paths)} article editions would change. Rerun with --force to apply."
                )
            return 0
        if args.import_package:
            article_id, findings = import_package(repo, args.import_package, separate=args.import_separately)
            for severity, path, message in findings:
                print(f"{severity}\t{path}\t{message}")
            print(f"Imported {article_id}")
            return 0
        if args.renumber_all:
            prefix, width = args.renumber_all
            try:
                digits = int(width)
            except ValueError:
                raise ValueError("The number of digits must be an integer.") from None
            mapping = renumber_all(
                repo, prefix, digits, separator=args.separator, force=args.force
            )
            for old, new in mapping.items():
                print(f"{old} → {new}")
            identifiers = repo.config["identifiers"]
            separator = args.separator or identifiers["separator"]
            sample = f"{prefix}{separator}{identifiers['start']:0{digits}d}"
            print(f"Identifier format: {sample} ({digits} digits)")
            if args.force:
                print(f"Renumbered {len(mapping)} articles. Validate the collection and refresh its exports.")
            else:
                print(
                    f"Preview only: {len(mapping)} articles would change. "
                    "Stop KB Forge, back up the collection, then rerun with --force to apply."
                )
            return 0
        if args.renumber:
            old, new = args.renumber
            changed = renumber(repo, old, new, force=args.force)
            for path in changed:
                print(path.relative_to(repo.root))
            if args.force:
                print(
                    f"Renumbered {old} to {new}. Validate the collection and refresh its exports."
                )
            else:
                print(
                    f"Preview only: {old} → {new}. Stop KB Forge, back up the collection, then rerun with --force to apply."
                )
            return 0
        if package_export:
            count = export_packages(
                repo, args.output, article_id=args.export_package, include_pdfs=args.with_pdfs
            )
            print(f"Exported {count} article package{'s' if count != 1 else ''} to {args.output}")
            return 0
        if args.export_site:
            export_html(repo, args.output, include_pdfs=not args.html_only, include_api=args.include_api)
            print(args.output / "index.html")
            return 0
        if args.export_theme:
            export_theme(repo, args.export_theme)
            print(args.export_theme)
            return 0
        if args.import_theme:
            import_theme(repo, args.import_theme)
            print(f"Applied theme to {repo.root}")
            return 0
        if args.export_pdfs:
            count = export_pdfs(repo, args.output)
            unit = "PDF" if count == 1 else "PDFs"
            print(f"Exported {count} {unit} to {args.output}")
            return 0
        if args.export_pdf:
            import tempfile

            data = export_pdf(repo, repo.article_path(*args.export_pdf))
            args.output.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(
                dir=args.output.parent, delete=False
            ) as stream:
                temp = Path(stream.name)
            try:
                temp.write_bytes(data)
                os.replace(temp, args.output)
            finally:
                temp.unlink(missing_ok=True)
            print(args.output)
            return 0
        if args.knowledge_report:
            print(json.dumps(knowledge_report(repo), indent=2))
            return 0
        if args.validate:
            findings = repo.validate()
            for severity, path, message in findings:
                print(f"{severity}\t{path}\t{message}")
            return int(any(severity == "Error" for severity, _, _ in findings))
        schedule = backup_schedule(repo) if repo else None
        workspace_ip = ip_address("127.0.0.1")
        interfaces = []
        if args.allow_anonymous_workspace is not None:
            try:
                workspace_ip = ip_address(args.allow_anonymous_workspace)
            except ValueError:
                raise ValueError("--allow-anonymous-workspace requires a numeric IP address.") from None
            if workspace_ip.is_loopback or not browser_address(workspace_ip):
                raise ValueError(
                    "--allow-anonymous-workspace requires a specific non-loopback unicast IP address."
                )
            interfaces = discover_interfaces()
            require_assigned_address(workspace_ip, interfaces)
        if not 0 <= args.port <= 65535:
            raise ValueError("--port must be between 0 and 65535.")
        manager = CollectionWorkspaces(Handler, scope=os.environ.get("KBFORGE_COLLECTION_SCOPE")) if workspace_ip.is_loopback else None
        supervisor = ChildSession.current()
        if supervisor and not manager:
            raise ValueError("Supervised restarts are supported only for a local workspace.")
        workspaces = supervisor.launch.get("workspaces") if supervisor else None
        if workspaces:
            primary = str(repo.root) if repo else None
            if primary != workspaces[0]["root"]:
                raise ValueError("The replacement would change the primary collection.")
            args.port = workspaces[0]["port"]
        if manager:
            manager.supervisor = supervisor
        try:
            server = manager.bind(repo, args.port) if manager else AddressHTTPServer(
                workspace_ip, args.port, partial(Handler, repo, secrets.token_hex(32))
            )
        except OSError as error:
            raise ValueError(
                f"Could not start the workspace at {authority(workspace_ip, args.port)}: {error}. "
                "Check the selected IP address, or choose another port with --port."
            ) from error
        with server:
            if not manager:
                server.write_lock = threading.Lock()
                server.update_lock = threading.Lock()
            elif repo:
                manager.remember(repo)
            stop = threading.Event()

            def update_worker():
                while not stop.is_set():
                    with server.update_lock:
                        if getattr(server, "restart_required", False):
                            continue_after = 1
                        else:
                            continue_after = 15 * 60
                            if supervisor:
                                with suppress(OSError, ValueError):
                                    server.update_available = supervisor.check(background=True) is not None
                            else:
                                server.update_available = update_available()
                        if manager:
                            manager.update_available = getattr(server, "update_available", False)
                    stop.wait(continue_after)

            def backup_worker():
                while not stop.is_set():
                    if supervisor and (not supervisor.enabled() or manager.restart_required):
                        stop.wait(.5)
                        continue
                    with server.write_lock:
                        if getattr(server, "restart_required", False):
                            if not supervisor:
                                return
                            continue
                        roots = [root for root in manager.servers if root is not None] if manager else [repo.root]
                        for root in roots:
                            try:
                                collection = Repository(root)
                                if manager:
                                    manager.check_output_paths(collection)
                                assigned = backup_schedule(collection)
                                output = run_scheduled_backup(collection, assigned) if assigned else None
                                if output:
                                    print(f"Scheduled backup: {output}", flush=True)
                            except (ValueError, OSError) as error:
                                print(f"KB Forge scheduled backup: {error}", file=sys.stderr, flush=True)
                    stop.wait(60)

            worker = threading.Thread(target=backup_worker) if schedule or manager else None
            print("Deployment mode: LOCAL" if workspace_ip.is_loopback else "Deployment mode: LAN WORKSPACE")
            print(f"Listening address: {workspace_ip}")
            print(f"Port: {server.server_port}")
            if workspace_ip.is_loopback:
                print("Network access: Host only. Local authoring and administration protected by a form token.")
            else:
                print_interfaces(interfaces, workspace_ip)
                print("Access policy: Anonymous HTTP. Anyone who can connect can edit and administer this workspace.")
            print(
                f"KB Forge is running at http://{authority(workspace_ip, server.server_port)}",
                flush=True,
            )
            if worker:
                worker.start()
            threading.Thread(target=update_worker, daemon=True).start()
            try:
                if workspaces:
                    for retained in workspaces[1:]:
                        other = Repository(retained["root"])
                        require_clean(other.path("registry"))
                        backup_schedule(other)
                        manager.start_collection(other, retained["port"])
                if supervisor:
                    def watch_supervisor():
                        while not stop.wait(.2):
                            if supervisor.stopping():
                                with manager.write_lock:
                                    manager.closing = True
                                server.shutdown()
                                return
                            if supervisor.pending and supervisor.outcome(supervisor.pending):
                                with manager.write_lock:
                                    supervisor.pending = ""
                                    manager.mark_restart(False)

                    supervisor.ready(manager.addresses())
                    threading.Thread(target=watch_supervisor, daemon=True).start()
                server.serve_forever()
            finally:
                stop.set()
                if worker:
                    worker.join()
                if manager:
                    manager.close()
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(f"KB Forge: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
