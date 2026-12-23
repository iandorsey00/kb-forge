"""Local-only pages for searchable source documents and reviewed article creation."""

import base64
from contextlib import nullcontext, suppress
from hashlib import sha256
from ipaddress import ip_address
import json
from pathlib import Path
import shutil
import sqlite3
from tempfile import TemporaryDirectory
from time import monotonic
from urllib.parse import quote, urlencode

from .importing import (MAX_SOURCE, Source, asset_bytes, confirmation_record, digest, inspect_import, install_import,
                        portable_markdown, recover_import_confirmation)
from .management import hidden, options
from .pdf_import import PAGE_COUNT
from .pdf_process import pdf_tool
from .publishing import article_url, esc
from .presentation import MAX_ORIGINAL_PDF, original_mode, valid_source_date
from .repository import article_source
from .source_catalog import SourceCatalog, searchable
from .source_editorial import (ELIGIBILITY, ai_review_enabled, credited_source_author, date_history, date_suggestions,
                               editorial_state, save_date, save_eligibility)
from .source_profile_ui import ASSIGNMENTS, PROFILE_SCRIPT, PROFILE_SETTINGS, assignment_action, assignment_form, profile_settings
from .source_profiles import EXCLUDED, UNASSIGNED, label_for, profiles
from .source_relations import DECISIONS, candidates, review
from .workspace_ui import checkbox

PAGE = "/sources"
ORIGINAL = PAGE + "/original"
PREVIEW = PAGE + "/page"
REVIEW = PAGE + "/review"
ROUTES = {PAGE, ORIGINAL, PREVIEW, REVIEW, PROFILE_SETTINGS, PROFILE_SCRIPT, ASSIGNMENTS}
COVERAGE = {"full": "Full text", "partial": "Partial text", "metadata": "Metadata only"}
LOCATION_STATUS = {key: key.capitalize() for key in
                   ("available", "missing", "changed", "unreadable", "unverified", "outside roots")}
INDEXING = {"pending": "Pending extraction", "indexed": "Indexing complete"}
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


def source_filters(db, values):
    filters = {key: values.get(key, "") for key in
               ("q", "coverage", "location_status", "profile", "folder", "file_format", "indexing", "eligibility")}
    filters["q"] = filters["q"][:240]
    known = {profile["key"] for profile in profiles(db)} | {UNASSIGNED, EXCLUDED}
    permitted = {"coverage": COVERAGE, "location_status": LOCATION_STATUS, "profile": known, "indexing": INDEXING,
                 "eligibility": ELIGIBILITY if ai_review_enabled(db) else {}}
    if any(filters[key] and filters[key] not in choices for key, choices in permitted.items()):
        raise ValueError("Choose a listed source filter.")
    return filters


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
    def source_profiles_settings_panel(self):
        if self.repo and private_source_workspace(self):
            return f'<section class="panel"><h2>Source documents</h2><p>{link("Manage source profiles", PROFILE_SETTINGS)}</p></section>'
        return ""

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
            if target == PROFILE_SCRIPT and not write:
                self.send_content(Path(__file__).with_name("source-profiles.js").read_bytes(),
                                  content_type="text/javascript; charset=utf-8")
                return
            if target == PROFILE_SETTINGS and not catalog.ready():
                catalog.initialize()
            with (catalog.lock() if write else nullcontext()), catalog.connect(write=write) as db:
                if target == PROFILE_SETTINGS:
                    profile_settings(self, db, method, values)
                    return
                if write and target == ASSIGNMENTS:
                    assignment_action(self, catalog, db, values, source_filters, number)
                    return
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
                    action = values.get("action")
                    if action == "relate":
                        review(catalog, db, record["id"], number(values.get("candidate")), values.get("decision", ""))
                    elif action == "source-date":
                        save_date(db, record, values.get("source_revision_date", "").strip(),
                                  values.get("date_evidence", "").strip(), values.get("fingerprint", ""))
                    elif action == "eligibility":
                        save_eligibility(db, record, values.get("eligibility", ""), values.get("fingerprint", ""))
                    else:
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
        filters = source_filters(db, values)
        query = filters["q"]
        page = number(values.get("page"), default=1, limit=10000)
        records, total = catalog.records(db, page=page, query=query, **{key: val for key, val in filters.items() if key != "q"})
        summary = catalog.summary(db)
        definitions = {profile["key"]: profile["label"] for profile in profiles(db)}
        cards = []
        for record in records:
            record_id = record["id"]
            title = record["title"] or record["name"]
            filename = f' · {esc(record["name"])}' if title != record["name"] else ""
            original = (link("Open original", ORIGINAL, record=record_id) if record["available"]
                        else "Original unavailable")
            issues = json.loads(record["notices"]) if record["coverage"] == "metadata" and not record["pending"] else []
            excerpt = f'<p>{esc(issues[0])}</p>' if issues else result_snippet(record["body"], query)
            preferred, details_link = self.source_result_link(catalog, db, record, title)
            profile = label_for(definitions, record["profile_key"], record["excluded"])
            cards.append(
                f'<article class="card"><h2>{preferred}</h2>'
                f'<label class="check-inline"><input type="checkbox" form="bulk-source-assignment" '
                f'name="source_record" value="{record_id}"> Select source #{record_id}</label>'
                f'<p class="muted">{esc(profile)} · {esc(coverage_label(record))}{filename} · '
                f'{record["paths"]} original path{"s" if record["paths"] != 1 else ""}</p>'
                f'{excerpt}<p>{details_link}{original}</p></article>'
            )
        previous = link("Previous", page=page - 1, **filters) if page > 1 else ""
        following = link("Next", page=page + 1, **filters) if page * 50 < total else ""
        folders, formats = catalog.location_filters(db)
        profile_choices = [("", "All included sources"), *definitions.items(),
                           (UNASSIGNED, "Unassigned"), (EXCLUDED, "Excluded")]
        selects = (
            ("profile", "Profile", profile_choices),
            ("folder", "Folder", [("", "Any folder"), *((value, value) for value in folders)]),
            ("file_format", "File format", [("", "Any format"), *((value, value) for value in formats)]),
            ("indexing", "Indexing status", [("", "Any indexing status"), *INDEXING.items()]),
            ("coverage", "Text coverage", [("", "Any text coverage"), *COVERAGE.items()]),
            ("location_status", "Original status", [("", "Any original status"), *LOCATION_STATUS.items()]),
        )
        if ai_review_enabled(db):
            selects += (("eligibility", "AI eligibility", [("", "Any decision"), *ELIGIBILITY.items()]),)
        filter_controls = "".join(f'<label>{esc(label)} <select name="{key}">{options(choices, filters[key])}</select></label>'
                                  for key, label, choices in selects)
        counts = summary["coverage"]
        details = (f'Index totals · {summary["records"]} sources · {summary["original_paths"]} paths · {counts["full"]} full text · '
                   f'{counts["partial"]} partial text · {counts["metadata"]} metadata only · '
                   f'{summary["unavailable_paths"]} unavailable paths · {summary["excluded_records"]} excluded')
        bulk = assignment_form(self, db, filter_fields=filters) if records else ""
        self.page("Source documents", f'''<h1>Source documents</h1><p>{link("Source profiles", PROFILE_SETTINGS)}</p>
<form action="{PAGE}" role="search">
<label for="source-query">Search filenames, titles, and text</label>
<input id="source-query" type="search" name="q" value="{esc(query)}" maxlength="240">
<div class="source-filters">{filter_controls}</div>
<button>Search sources</button></form><p class="muted">{details}</p>
<p>{total} {"matching sources" if any(filters.values()) else "sources"}</p>{bulk}
<div class="source-results">{"".join(cards) or "<p>No source documents found.</p>"}</div>
<nav class="toolbar" aria-label="Source result pages">{previous} {following}</nav>''')

    def source_result_link(self, catalog, db, record, title):
        record_id = record["id"]
        detail = link(title, record=record_id)
        if record["excluded"] or not record["available"]:
            return detail, ""
        if record["preferred_view"] == "preview":
            pdf = next((row for row in catalog.locations(db, record_id)
                        if row["status"] == "available" and Path(row["relative_path"]).suffix.lower() == ".pdf"), None)
            if pdf and 0 < pdf["size_bytes"] <= MAX_SOURCE and shutil.which("pdftoppm") and shutil.which("pdfinfo"):
                return link(title, PREVIEW, record=record_id, location=pdf["id"], page=1), link("Source details", record=record_id) + " · "
        if record["preferred_view"] in ("original", "preview"):
            return link(title, ORIGINAL, record=record_id), link("Source details", record=record_id) + " · "
        if record["profile_key"] and record["body"]:
            return f'<a href="{esc(url(record=record_id))}#source-text">{esc(title)}</a>', link("Source details", record=record_id) + " · "
        return detail, ""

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
        former_paths = [row["original_path"] for row in catalog.former_locations(db, record_id)]
        former = ("<h2>Former locations</h2>" + notices(former_paths)) if former_paths else ""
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
        elif (record["proposal"] or record["profile_strategy"] == "original-pdf") and not record["excluded"]:
            draft = f'<p>{link("Review a new draft", REVIEW, record=record_id)}</p>'
        fidelity = (' · Compare layout or graphics before creating a draft'
                    if record["fidelity"] == "review" and not record["excluded"] else "")
        language = options(((lang, lang) for lang in self.repo.config["languages"]), self.repo.config["languages"][0])
        extracted = f'<pre class="source-text">{esc(record["body"])}</pre>' if record["body"] else ""
        self.page("Source document", f'''<p>{link("Source documents")}</p>
<h1>{esc(record["title"] or record["name"])}</h1><p>{esc(coverage_label(record))}{fidelity}</p>
<h2>Source profile</h2><p>{esc(label_for({record["profile_key"]: record["profile_label"]}, record["profile_key"], record["excluded"]))}</p>
{assignment_form(self, db, record=record)}
{notices(json.loads(record["notices"]))}
<h2>Original locations</h2><ul>{"".join(locations)}</ul>
{former}
<h2>Linked articles</h2>{related}
<form method="post" action="{PAGE}">{self.form_token()}{hidden("record", record_id)}
<label>Article ID <input name="article" required></label>
<label>Language edition <select name="language">{language}</select></label>
<button>Link existing article</button></form>{draft}
{f'<h2 id="source-text">Extracted text</h2>{extracted}' if extracted else ""}
{self.source_editorial_review(db, record)}
{self.source_version_review(db, record)}''')

    def source_editorial_review(self, db, record):
        current = editorial_state(db, record)
        metadata, markdown = portable_markdown(record["proposal"]) if record["proposal"] else ({}, "")
        author = credited_source_author(metadata, record["body"])
        dates, ambiguous = date_suggestions(record["body"], markdown=markdown, author=author)
        suggestions = [f"Possible source date {value} from {evidence}." for value, evidence in dates]
        if ambiguous:
            suggestions.append("Review ambiguous or conflicting source dates in the originals before confirming one.")
        common = self.form_token() + hidden("record", record["id"]) + hidden("fingerprint", record["fingerprint"])
        eligibility = ""
        if ai_review_enabled(db):
            eligibility = f'''<form method="post" action="{PAGE}">{common}{hidden("action", "eligibility")}
<label>AI eligibility <select name="eligibility">{options(ELIGIBILITY.items(), current["eligibility"])}</select></label>
<button>Save eligibility decision</button></form>'''
        history = [f"{value} · {evidence} · archived {archived} UTC"
                   for value, evidence, archived in date_history(db, record["id"])]
        previous = (f'<details><summary>Previous source date evidence</summary>{notices(history)}</details>'
                    if history else "")
        return f'''<h2>Source revision evidence</h2>{notices(suggestions)}
<form method="post" action="{PAGE}">{common}{hidden("action", "source-date")}
<label>Confirmed revision date <input name="source_revision_date" value="{esc(current["revision_date"])}"></label>
<label>Evidence location <input name="date_evidence" maxlength="2000" value="{esc(current["date_evidence"])}"></label>
<button>Save source date</button></form>{previous}{eligibility}'''

    def source_version_review(self, db, record):
        suggestions = []
        for row, reasons, paths, dates in candidates(self.repo, db, record):
            related = link(row["title"] or row["name"], record=row["id"])
            choices = options(DECISIONS.items(), "defer")
            evidence = "; ".join(reasons + [path[0] for path in paths] + dates)
            suggestions.append(f'''<li>{related}<p>{esc(evidence)}</p>
<form method="post" action="{PAGE}">{self.form_token()}{hidden("record", record["id"])}
{hidden("action", "relate")}{hidden("candidate", row["id"])}
<label>Version decision <select name="decision">{choices}</select></label>
<button>Save version decision</button></form></li>''')
        if not suggestions:
            return ""
        return f'<h2>Possible alternate editions</h2><ul>{"".join(suggestions)}</ul>'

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
<figure data-image-viewer><img class="source-preview" src="data:image/png;base64,{image}" alt="Original PDF page {page}"></figure>''')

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
            self.redirect(url(PAGE if record["excluded"] else REVIEW, record=record_id))
            return
        if record["excluded"]:
            raise ValueError("Restore this excluded source before creating a draft.")
        if not record["proposal"] and record["profile_strategy"] != "original-pdf":
            raise ValueError("This source has no editable conversion. Open and review the original.")
        original, body = (portable_markdown(record["proposal"]) if record["proposal"] else
                          ({"title": record["title"] or Path(record["name"]).stem}, ""))
        config = self.repo.config
        metadata = dict(original)
        metadata.setdefault("language", config["languages"][0])
        if self.command != "POST" and (author := credited_source_author(original, record["body"])):
            metadata["author"] = author
        if self.command != "POST" and (confirmed := editorial_state(db, record)["revision_date"]):
            metadata.setdefault("source_revision_date", confirmed)
        template = record["profile_template"]
        copy_credit = config.get("workspace", {}).get("source_author_as_owner") is True
        default_type = "article" if "article" in self.repo.templates else next(iter(self.repo.templates), "")
        metadata.setdefault("type", template if template in self.repo.templates else default_type)
        findings = ""
        signature = ""
        permitted = False
        requires_review = record["fidelity"] == "review"
        separate = values.get("separate") == "yes"
        if self.command == "POST":
            metadata.update({key: values.get(key, "") for key in ("title", "owner", "language", "type")})
            if author := values.get("author", "").strip():
                metadata["author"] = author
                if copy_credit and not metadata["owner"].strip():
                    metadata["owner"] = author
            body = values.get("body", "")
            direct = original_mode(self.repo, metadata)
            if not body.strip() and not direct:
                raise ValueError("Enter Markdown content for the new draft.")
            if value := values.get("source_revision_date", "").strip():
                if not valid_source_date(value):
                    raise ValueError("Use YYYY, YYYY-MM, or YYYY-MM-DD for the selected source date.")
                metadata["source_revision_date"] = value
            if note := values.get("cover_note", "").strip():
                metadata["cover_note"] = note
            if metadata["title"] != original.get("title") and original.get("title"):
                metadata.setdefault("legacy_title", original["title"])
            if direct:
                row = next((loc for loc in catalog.locations(db, record_id) if loc["status"] == "available"
                            and Path(loc["relative_path"]).suffix.lower() == ".pdf"), None)
                if not row or not 0 < row["size_bytes"] <= MAX_ORIGINAL_PDF:
                    raise ValueError("Choose an available original PDF up to 64 MiB.")
                with catalog.original(row) as (stream, size):
                    data = stream.read(size + 1)
                    if len(data) != size:
                        raise ValueError("The original PDF changed while preparing the preview.")
                name = "original.pdf"
                asset_bytes(name, data)
                metadata["original_pdf"] = name
                source = Source({"source.md": article_source(metadata, body, raw_body=True).encode("utf-8")},
                                {name: data}, "pdf:" + sha256(data).hexdigest())
                requires_review = True
            else:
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
                if not direct:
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
<label>Credited author <input name="author" value="{esc(metadata.get("author", ""))}"></label>
<label>Owner <input name="owner" value="{esc(metadata.get("owner", ""))}"{"" if copy_credit else " required"}></label>
<label>Language <select name="language">{language}</select></label>
<label>Document type <select name="type">{types}</select></label>
<label>Confirmed source revision date <input name="source_revision_date" value="{esc(metadata.get("source_revision_date", ""))}"></label>
<label>Cover note <textarea name="cover_note" rows="3" maxlength="2000">{esc(metadata.get("cover_note", ""))}</textarea></label>
<label>Draft Markdown <textarea name="body" rows="18">{esc(body)}</textarea></label>
<label class="check-inline"><input type="checkbox" name="separate" value="yes"{separate_checked}>
Create a separate draft even if a possible match exists.</label>
<button name="action" value="preview" formnovalidate>Preview draft</button>{checks}</form>''')
