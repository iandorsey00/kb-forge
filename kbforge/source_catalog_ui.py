"""Local-only pages for searchable source documents and reviewed article creation."""

import base64
from contextlib import nullcontext, suppress
from ipaddress import ip_address
import json
from pathlib import Path
import shutil
import sqlite3
from tempfile import TemporaryDirectory
from time import monotonic
from urllib.parse import quote, urlencode

from .importing import confirmation_record, digest, inspect_import, install_import, portable_markdown, recover_import_confirmation
from .management import hidden, options
from .pdf_import import PAGE_COUNT
from .pdf_process import pdf_tool
from .publishing import article_url, esc
from .repository import article_source
from .source_catalog import SourceCatalog, searchable
from .workspace_ui import checkbox

PAGE = "/sources"
ORIGINAL = PAGE + "/original"
PREVIEW = PAGE + "/page"
REVIEW = PAGE + "/review"
ROUTES = {PAGE, ORIGINAL, PREVIEW, REVIEW}
COVERAGE = {"full": "Full text", "partial": "Partial text", "metadata": "Metadata only"}
LOCATION_STATUS = {key: key.capitalize() for key in
                   ("available", "missing", "changed", "unreadable", "unverified", "outside roots")}
WORD_FORMATS = {
    ".doc": "application/msword",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".docm": "application/vnd.ms-word.document.macroEnabled.12",
}


def url(endpoint=PAGE, **params):
    return endpoint + ("?" + urlencode(params) if params else "")


def link(label, endpoint=PAGE, **params):
    return f'<a href="{esc(url(endpoint, **params))}">{esc(label)}</a>'


def number(value, *, default=None, limit=2**63 - 1):
    if value is None and default is not None:
        return default
    if not value or len(value) > 19 or not value.isascii() or not value.isdecimal() or not 1 <= int(value) <= limit:
        raise ValueError("Choose a valid source record or page.")
    return int(value)


def private_source_workspace(handler):
    return (ip_address(handler.server.server_address[0]).is_loopback
            and ip_address(handler.client_address[0]).is_loopback)


def notices(messages):
    return '<ul>' + "".join(f'<li>{esc(message)}</li>' for message in messages) + '</ul>' if messages else ""


def coverage_label(record):
    return "Indexing pending" if record["pending"] else COVERAGE[record["coverage"]]


def result_snippet(body, query):
    if not body or not query:
        return ""
    for paragraph in body.splitlines():
        if any(term in searchable(paragraph) for term in searchable(query).split()[:16]):
            return f'<p>{esc(paragraph[:220])}</p>'
    return ""


def original_type(name):
    suffix = Path(name).suffix.lower()
    return "application/pdf" if suffix == ".pdf" else WORD_FORMATS.get(suffix, "application/octet-stream")


class SourceCatalogPages:
    def has_source_catalog(self):
        if self.repo and private_source_workspace(self):
            with suppress(OSError, ValueError):
                return SourceCatalog(self.repo).ready()
        return False

    def source_dispatch(self, method, target, values):
        if (not self.repo or not private_source_workspace(self)
                or self.headers.get("Sec-Fetch-Site") == "cross-site"):
            self.send_error(404, "Page unavailable")
            return
        catalog = SourceCatalog(self.repo)
        try:
            write = method == "POST"
            with (catalog.lock() if write else nullcontext()), catalog.connect(write=write) as db:
                record_id = values.get("record")
                if method == "GET" and target == PAGE and not record_id:
                    self.source_search(catalog, db, values)
                    return
                record = catalog.record(db, number(record_id))
                if method == "GET" and target == ORIGINAL:
                    self.source_original(catalog, db, record, values)
                elif method == "GET" and target == PREVIEW:
                    self.source_preview(catalog, db, record, values)
                elif target == REVIEW:
                    self.source_review(catalog, db, record, values)
                elif method == "POST" and target == PAGE:
                    catalog.link(db, record["id"], values.get("article", ""), values.get("language", ""))
                    self.redirect(url(record=record["id"]))
                elif method == "GET" and target == PAGE:
                    self.source_detail(catalog, db, record)
                else:
                    self.send_error(404, "Page unavailable")
        except (OSError, ValueError, sqlite3.Error) as error:
            message = ("The source catalog could not be read. Check its local index."
                       if isinstance(error, sqlite3.Error) else str(error))
            self.page("Source document unavailable", f"<h1>Source document unavailable</h1>"
                      f"<p>{esc(message)}</p><p>{link('Back to source documents')}</p>", 400)

    def source_search(self, catalog, db, values):
        query = values.get("q", "")[:240]
        page = number(values.get("page"), default=1, limit=10000)
        coverage, location = (values.get(key, "") for key in ("coverage", "location_status"))
        if (coverage and coverage not in COVERAGE) or (location and location not in LOCATION_STATUS):
            raise ValueError("Choose a listed text coverage or original status.")
        records, total = catalog.records(db, query, page, coverage=coverage, location_status=location)
        summary = catalog.summary(db)
        cards = []
        for record in records:
            record_id = record["id"]
            title = record["title"] or record["name"]
            filename = f' · {esc(record["name"])}' if title != record["name"] else ""
            original = (link("Open original", ORIGINAL, record=record_id) if record["available"]
                        else "Original unavailable")
            issues = json.loads(record["notices"]) if record["coverage"] == "metadata" and not record["pending"] else []
            excerpt = f'<p>{esc(issues[0])}</p>' if issues else result_snippet(record["body"], query)
            cards.append(
                f'<article class="card"><h2>{link(title, record=record_id)}</h2>'
                f'<p class="muted">{esc(coverage_label(record))}{filename} · '
                f'{record["paths"]} original path{"s" if record["paths"] != 1 else ""}</p>'
                f'{excerpt}<p>{original}</p></article>'
            )
        filters = {"q": query, "coverage": coverage, "location_status": location}
        previous = link("Previous", page=page - 1, **filters) if page > 1 else ""
        following = link("Next", page=page + 1, **filters) if page * 50 < total else ""
        coverage_options = options([("", "Any text coverage"), *COVERAGE.items()], coverage)
        status_options = options([("", "Any original status"), *LOCATION_STATUS.items()], location)
        counts = summary["coverage"]
        details = (f'{summary["records"]} sources · {summary["original_paths"]} paths · {counts["full"]} full text · '
                   f'{counts["partial"]} partial text · {counts["metadata"]} metadata only · '
                   f'{summary["unavailable_paths"]} unavailable paths')
        self.page("Source documents", f'''<h1>Source documents</h1>
<form action="{PAGE}" role="search">
<label for="source-query">Search filenames, titles, and text</label>
<input id="source-query" type="search" name="q" value="{esc(query)}" maxlength="240">
<label>Text coverage <select name="coverage">{coverage_options}</select></label>
<label>Original status <select name="location_status">{status_options}</select></label>
<button>Search sources</button></form><p class="muted">{details}</p>
<p>{total} {"matching sources" if query or coverage or location else "sources"}</p>
<div class="source-results">{"".join(cards) or "<p>No source documents found.</p>"}</div>
<nav class="toolbar" aria-label="Source result pages">{previous} {following}</nav>''')

    def source_detail(self, catalog, db, record):
        record_id = record["id"]
        locations = []
        for row in catalog.locations(db, record_id):
            original = preview = ""
            if row["status"] == "available":
                original = link("Open original", ORIGINAL, record=record_id, location=row["id"])
                if Path(row["relative_path"]).suffix.lower() == ".pdf":
                    preview = f' · {link("Preview PDF page", PREVIEW, record=record_id, location=row["id"], page=1)}'
            locations.append(f'<li><span>{esc(row["original_path"])}</span> · {esc(row["status"])} '
                             f'{original}{preview}<p>{esc(row["issue"])}</p></li>')
        links = []
        for article_id, language in db.execute("SELECT article_id, language FROM article_links WHERE record_id = ? "
                                                "ORDER BY article_id, language", (record_id,)):
            path = self.repo.article_path(article_id, language)
            label = f'{article_id} · {language}'
            links.append(f'<li><a href="{esc(article_url(path))}">{esc(label)}</a></li>'
                         if path.is_file() else f'<li>{esc(label)} · article unavailable</li>')
        related = f'<ul>{"".join(links)}</ul>' if links else ''
        draft = ""
        receipt = confirmation_record(catalog.receipt(record_id))
        if receipt:
            linked = db.execute("SELECT 1 FROM article_links WHERE record_id=? AND article_id=? AND language=?",
                                (record_id, receipt.get("article_id"), receipt.get("language"))).fetchone()
            if not linked:
                draft = (f'<form method="post" action="{REVIEW}">{self.form_token()}{hidden("record", record_id)}'
                         '<button name="action" value="recover">Check previous draft creation</button></form>')
        elif record["proposal"]:
            draft = f'<p>{link("Review a new draft", REVIEW, record=record_id)}</p>'
        fidelity = (' · Compare layout or graphics before creating a draft' if record["fidelity"] == "review" else "")
        language = options(((lang, lang) for lang in self.repo.config["languages"]), self.repo.config["languages"][0])
        extracted = f'<pre class="source-text">{esc(record["body"])}</pre>' if record["body"] else ""
        self.page("Source document", f'''<p>{link("Source documents")}</p>
<h1>{esc(record["title"] or record["name"])}</h1><p>{esc(coverage_label(record))}{fidelity}</p>
{notices(json.loads(record["notices"]))}
<h2>Original locations</h2><ul>{"".join(locations)}</ul>
<h2>Linked articles</h2>{related}
<form method="post" action="{PAGE}">{self.form_token()}{hidden("record", record_id)}
<label>Article ID <input name="article" required></label>
<label>Language edition <select name="language">{language}</select></label>
<button>Link existing article</button></form>{draft}
{f"<h2>Extracted text</h2>{extracted}" if extracted else ""}''')

    def source_original(self, catalog, db, record, values):
        location = values.get("location")
        row = catalog.location(db, record["id"], number(location) if location is not None else None)
        name = Path(row["relative_path"]).name
        kind = original_type(name)
        disposition = "inline" if kind == "application/pdf" else "attachment"
        with catalog.original(row) as (stream, size), suppress(ConnectionError):
            self.content_headers(200, kind, size, f"{disposition}; filename*=UTF-8''{quote(name, safe='')}")
            remaining = size
            while remaining and (chunk := stream.read(min(remaining, 1024 * 1024))):
                self.wfile.write(chunk)
                remaining -= len(chunk)

    def source_preview(self, catalog, db, record, values):
        row = catalog.location(db, record["id"], number(values.get("location")))
        if Path(row["relative_path"]).suffix.lower() != ".pdf":
            raise ValueError("Page previews are available for PDFs.")
        renderer, inspector = shutil.which("pdftoppm"), shutil.which("pdfinfo")
        if not renderer or not inspector:
            raise ValueError("Install Poppler’s pdftoppm and pdfinfo to preview PDF pages.")
        page = number(values.get("page"), default=1, limit=10000)
        deadline = monotonic() + 15

        def check():
            if monotonic() > deadline:
                raise ValueError("PDF page rendering took too long. Open the original instead.")

        with TemporaryDirectory(dir=catalog.directory) as temporary:
            path, _ = catalog.snapshot(row, temporary)
            info, _ = pdf_tool(inspector, [str(path)], label="PDF page count", check=check, limit=64 * 1024)
            count = PAGE_COUNT.search(info)
            if not count or page > int(count[1]):
                raise ValueError("That page is unavailable. Open the original to check its pages.")
            last = int(count[1])
            png, _ = pdf_tool(renderer, ["-f", str(page), "-l", str(page), "-singlefile", "-scale-to", "1600",
                                             "-png", str(path)], label="PDF page preview", check=check, limit=8 * 1024 * 1024)
        if not png.startswith(b"\x89PNG\r\n\x1a\n"):
            raise ValueError("That page could not be rendered. Open the original to check its pages.")
        links = link("Open original PDF", ORIGINAL, record=record["id"], location=row["id"])
        previous = link("Previous page", PREVIEW, record=record["id"], location=row["id"], page=page - 1) if page > 1 else ""
        following = link("Next page", PREVIEW, record=record["id"], location=row["id"], page=page + 1) if page < last else ""
        image = base64.b64encode(png).decode("ascii")
        self.page("PDF page preview", f'''<p>{link("Back to source", record=record["id"])}</p>
<h1>{esc(record["title"] or record["name"])} · Page {page} of {last}</h1>
<nav class="toolbar" aria-label="PDF pages">{links} {previous} {following}</nav>
<form action="{PREVIEW}">{hidden("record", record["id"])}{hidden("location", row["id"])}
<label>Page <input type="number" name="page" min="1" max="{min(last, 10000)}" value="{page}" required></label>
<button>Go to page</button></form>
<img class="source-preview" src="data:image/png;base64,{image}" alt="Original PDF page {page}">''')

    def source_review(self, catalog, db, record, values):
        record_id = record["id"]
        receipt = catalog.receipt(record_id)
        if self.command == "POST" and receipt.exists():
            saved = recover_import_confirmation(self.repo, receipt)
            if saved.get("status") == "committed":
                catalog.link(db, record_id, saved["article_id"], saved["language"])
                self.redirect(url(record=record_id))
                return
        if self.command == "POST" and values.get("action") == "recover":
            self.redirect(url(REVIEW, record=record_id))
            return
        if not record["proposal"]:
            raise ValueError("This source has no editable conversion. Open and review the original.")
        original, body = portable_markdown(record["proposal"])
        config = self.repo.config
        metadata = dict(original)
        metadata.setdefault("language", config["languages"][0])
        metadata.setdefault("type", next(iter(self.repo.templates), ""))
        findings = ""
        signature = ""
        permitted = False
        requires_review = record["fidelity"] == "review"
        separate = values.get("separate") == "yes"
        if self.command == "POST":
            metadata.update({key: values.get(key, "") for key in ("title", "owner", "language", "type")})
            body = values.get("body", "")
            if not body.strip():
                raise ValueError("Enter Markdown content for the new draft.")
            source = catalog.proposal(db, record, article_source(metadata, body, raw_body=True).encode("utf-8"))
            with TemporaryDirectory(dir=catalog.directory) as temporary:
                plan = inspect_import(self.repo, source, Path(temporary))
            signature = digest([record["fingerprint"], record["indexed_hash"], record["notices"], plan.signature, separate])
            permitted = plan.permitted(separate=separate)
            findings = notices([f"{level}: {message}" for level, _, message in plan.findings] +
                               [f"Possible match {article_id}: {', '.join(reasons)}" for article_id, reasons in plan.duplicates])
            if values.get("action") == "apply":
                if signature != values.get("signature") or not permitted:
                    raise ValueError("The draft or collection changed. Open a fresh preview before creating the draft.")
                if values.get("confirm") != "yes" or (requires_review and values.get("acknowledge") != "yes"):
                    raise ValueError("Confirm the preview and acknowledge any fidelity warnings before creating the draft.")
                row = catalog.location(db, record_id, record["indexed_location"])
                with TemporaryDirectory(dir=catalog.directory) as temporary:
                    catalog.snapshot(row, temporary, fingerprint=record["indexed_hash"])
                result = install_import(self.repo, source, expected=plan.signature, separate=separate, confirmation=receipt)
                catalog.link(db, record_id, result.article_id, next(iter(result.editions)))
                self.redirect(url(record=record_id))
                return
        language = options(((lang, lang) for lang in config["languages"]), metadata["language"])
        types = options(((key, template["label"]) for key, template in self.repo.templates.items()), metadata["type"])
        checks = ""
        if permitted:
            checks = checkbox("confirm", "I reviewed this preview and want to create a draft.", control_id="source-draft-confirm")
            if requires_review:
                checks += checkbox("acknowledge", "I checked the original and reviewed the content or layout that may be missing.",
                                   control_id="source-fidelity-confirm", risk="override")
            checks += '<button name="action" value="apply">Create reviewed draft</button>'
        separate_checked = " checked" if separate else ""
        self.page("Review source draft", f'''<p>{link("Back to source", record=record_id)} ·
{link("Open original", ORIGINAL, record=record_id)}</p>
<h1>Review source draft</h1>{notices(json.loads(record["notices"]))}{findings}
<form method="post" action="{REVIEW}">{self.form_token()}{hidden("record", record_id)}{hidden("signature", signature)}
<label>Title <input name="title" value="{esc(metadata["title"])}" required></label>
<label>Owner <input name="owner" value="{esc(metadata.get("owner", ""))}" required></label>
<label>Language <select name="language">{language}</select></label>
<label>Document type <select name="type">{types}</select></label>
<label>Draft Markdown <textarea name="body" rows="18">{esc(body)}</textarea></label>
<label class="check-inline"><input type="checkbox" name="separate" value="yes"{separate_checked}>
Create a separate draft even if a possible match exists.</label>
<button name="action" value="preview" formnovalidate>Preview draft</button>{checks}</form>''')
