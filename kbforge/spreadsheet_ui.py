"""Local spreadsheet match, conversion evidence, and draft review pages."""

import csv
from io import StringIO
from pathlib import Path
import shutil
from time import monotonic
from urllib.parse import urlencode

from .document_ui import SavedReview, render_review
from .management import hidden, options, table
from .pdf_import import MAX_OCR_IMAGE, MAX_PAGES, OCR_LANGUAGES, probe_pdf_tools
from .pdf_process import pdf_tool
from .publishing import article_url, esc
from .repository import load_article
from .spreadsheet_batch import ACTIVE_ROWS, COMPLETE, SpreadsheetBatch, draft_defaults, preview_matches
from .importing import MAX_SOURCE, digest

PAGE = "/import/spreadsheet"


def route(**params):
    return PAGE + ("?" + urlencode(params) if params else "")


def controls(handler, action, label, batch="", key=""):
    return (f'<form method="post" action="{PAGE}">{handler.form_token()}{hidden("action", action)}'
            f'{hidden("batch", batch)}{hidden("file", key)}<button>{esc(label)}</button></form>')


def settings(values):
    keys = ("workbook", "roots", "worksheet", "link_column", "title_column", "first_row")
    return {key: values.get(key, "").strip() for key in keys}


def setup(handler, fields, batch=None, notice=""):
    if batch is None:
        form = f'''<form method="post" action="{PAGE}">{handler.form_token()}{hidden("action", "preview")}
<label>Local XLSX path <input name="workbook" value="{esc(fields.get("workbook", ""))}" required></label>
<label>Local PDF folders or ZIPs, one path per line <textarea name="roots" rows="4" required>{esc(fields.get("roots", ""))}</textarea></label>
<label>Worksheet name <input name="worksheet" value="{esc(fields.get("worksheet", ""))}" placeholder="First worksheet"></label>
<label>Link column <input name="link_column" value="{esc(fields.get("link_column", "A"))}" required></label>
<label>Title column <input name="title_column" value="{esc(fields.get("title_column", ""))}"></label>
<label>First data row <input name="first_row" type="number" min="1" value="{esc(fields.get("first_row", "2"))}" required></label>
<button>Preview PDF matches</button></form>'''
    else:
        rows = [(item["sheet"], item["cell"], item["title"], item["target"], item["state"],
                 batch["candidates"].get(item["selected"], {}).get("name", ""))
                for item in batch["items"].values()]
        form = table(("Worksheet", "Cell", "Title", "Workbook target", "Match", "Local PDF"), rows)
        form += (f'<form method="post" action="{PAGE}">{handler.form_token()}{hidden("action", "save")}'
                 + "".join(hidden(key, value) for key, value in fields.items())
                 + hidden("preview", digest(batch)) + '<button>Save matches for review</button></form>')
    handler.page("Spreadsheet import", f'''<p><a href="/import">Import article</a></p><h1>Spreadsheet import</h1>
<p>Use an XLSX export and PDFs already saved on this host. Download authenticated links in your signed-in browser.</p>
{f'<p role="status">{esc(notice)}</p>' if notice else ''}
{form}''')


def overview(handler, store, batch, notice=""):
    items = []
    for key, row in batch["items"].items():
        target = row.get("article_id", "")
        if target and row.get("language"):
            label = f'<a href="{esc(article_url(handler.repo.article_path(target, row["language"])))}">{esc(target)}</a>'
        else:
            label = esc(target)
        review = "Check previous confirmation" if row["state"] not in COMPLETE and store.receipt(batch, key).exists() else "Open row"
        items.append(f'<tr><td>{esc(row["sheet"])}</td><td>{esc(row["cell"])}</td><td>{esc(row["title"])}</td>'
                     f'<td>{esc(row["state"])}</td><td>{label}</td><td>'
                     f'<a href="{esc(route(file=key))}">{review}</a></td></tr>')
    conversion = f'''<form method="post" action="{PAGE}">{handler.form_token()}{hidden("action", "start")}
{hidden("batch", batch["id"])}
<label>Local OCR <select name="ocr">{options(OCR_LANGUAGES.items(), batch.get("ocr_language", ""))}</select></label>
<button>Convert staged rows</button><button name="probe" value="yes">Check isolated PDF tools</button></form>'''
    stage = controls(handler, "stage-next", "Stage the next matched rows", batch["id"])
    cancel = controls(handler, "cancel", "Cancel current conversions", batch["id"]) if store.converting() else ""
    archive = controls(handler, "archive", "Archive this batch", batch["id"]) if all(
        row["state"] in COMPLETE for row in batch["items"].values()
    ) else ""
    handler.page("Spreadsheet batch", f'''<p><a href="/import">Import article</a></p><h1>Spreadsheet batch</h1>
{f'<p role="status">{esc(notice)}</p>' if notice else ''}
<p><a href="{PAGE}">Refresh outcomes</a> · <a href="{route(view="titles")}">Download title register</a></p>
{stage}{conversion}{cancel}{archive}
<div class="table-wrap"><table><thead><tr><th>Worksheet</th><th>Cell</th><th>Title</th><th>Outcome</th>
<th>Article</th><th>Review</th></tr></thead><tbody>{"".join(items)}</tbody></table></div>''')


class SheetReview(SavedReview):
    url = PAGE
    new_only = True
    reason_required = True

    def details(self):
        row = self.batch["items"][self.key]
        evidence = route(file=self.key, view="evidence")
        return (super().details() + f'<p>{esc(row["sheet"])} · {esc(row["cell"])}</p>'
                f'<p><a href="{esc(evidence)}">Inspect original PDF pages</a></p>')


def row_page(handler, store, batch, key):
    store.item_path(batch, key)
    row = batch["items"][key]
    if row["state"] not in COMPLETE and store.receipt(batch, key).exists():
        body = controls(handler, "recover", "Check previous confirmation", batch["id"], key)
    elif row["state"] == "ready":
        render_review(handler, store, batch, key, review_type=SheetReview)
        return
    else:
        body = ""
        if row["state"] not in ACTIVE_ROWS | COMPLETE:
            candidates = batch["candidates"]
            # Candidate IDs keep the form scoped to the indexed roots and members.
            keys = sorted(candidates, key=lambda item: (item not in row["matches"], candidates[item]["name"].casefold(), item))
            items = [("", "Choose a PDF")] + [(item, f'{candidates[item]["root"] + 1} · {candidates[item]["name"]}')
                                             for item in keys if 0 < candidates[item]["size"] <= MAX_SOURCE]
            templates = [(kind, config["label"]) for kind, config in handler.repo.templates.items()]
            body = f'''<form method="post" action="{PAGE}">{handler.form_token()}{hidden("action", "stage")}
{hidden("batch", batch["id"])}{hidden("file", key)}
<label>Local PDF <select name="candidate" required>{options(items, row["selected"])}</select></label>
<label>Draft template <select name="template">{options(templates, draft_defaults(handler.repo, "")["type"])}</select></label>
<button>Stage this PDF</button></form>'''
        if row["state"] in {"failed", "cancelled", "interrupted"}:
            body += controls(handler, "retry", "Retry conversion", batch["id"], key)
        if row["state"] not in COMPLETE:
            body += controls(handler, "skip", "Skip this row", batch["id"], key)
    handler.page("Spreadsheet row", f'''<p><a href="{PAGE}">Spreadsheet batch</a></p>
<h1>{esc(row["sheet"])} · {esc(row["cell"])}</h1><p>{esc(row["title"])}</p>
<p>Workbook target <code>{esc(row["target"])}</code></p><p>{esc(row["state"])} {esc(row.get("message", ""))}</p>{body}''')


def evidence(handler, store, batch, key, page):
    folder = store.item_path(batch, key)
    if batch["items"][key]["state"] != "ready" or not 1 <= page <= MAX_PAGES:
        raise ValueError("Open the evidence for a converted PDF.")
    store.verify(batch, key)
    renderer = shutil.which("pdftoppm")
    if not renderer:
        raise ValueError("Install Poppler's pdftoppm to view page evidence.")
    deadline = monotonic() + 15

    def check():
        if monotonic() >= deadline:
            raise ValueError("The isolated PDF page rendering timed out.")

    image, _ = pdf_tool(renderer, ["-f", str(page), "-l", str(page), "-singlefile", "-scale-to", "1600", "-png",
                                     str(folder / "source.pdf")], check=check, label="Original PDF page",
                        limit=MAX_OCR_IMAGE)
    if not image.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("That original PDF page is unavailable.")
    handler.send_content(image, content_type="image/png")


def title_register(handler, batch):
    stream = StringIO(newline="")
    writer = csv.writer(stream)
    writer.writerow(("Worksheet", "Cell", "Article ID", "Language", "Earlier title", "Current title"))
    for row in batch["items"].values():
        article = row.get("article_id")
        language = row.get("language")
        if not article or not language:
            continue
        path = handler.repo.article_path(article, language)
        if path.is_file():
            details, _ = load_article(path)
            old = details.get("legacy_title") or row.get("title") or Path(row["name"]).stem
            values = (row["sheet"], row["cell"], article, language, old, details.get("title", ""))
            writer.writerow(["'" + text if text.lstrip().startswith(("=", "+", "-", "@")) else text for text in values])
    handler.send_content(stream.getvalue(), content_type="text/csv; charset=utf-8",
                         disposition='attachment; filename="spreadsheet-title-register.csv"')


def spreadsheet_page(handler, values):
    if not handler.local_sheet_import() or handler.headers.get("Sec-Fetch-Site") == "cross-site":
        handler.send_error(404)
        return
    store = SpreadsheetBatch(handler.repo)
    action = values.get("action", "")
    if handler.command == "POST" and action in ("preview", "save"):
        fields = settings(values)
        batch = preview_matches(fields["workbook"], fields["roots"].splitlines(), fields["worksheet"],
                                fields["link_column"].upper(), fields["title_column"].upper(), int(fields["first_row"]))
        if action == "save":
            store.save_matches(batch, values["preview"])
            handler.redirect(PAGE)
        else:
            setup(handler, fields, batch)
        return
    batch = store.mark_interrupted()
    if not batch:
        setup(handler, {})
        return
    key = values.get("file", "")
    if handler.command == "GET":
        if values.get("view") == "titles":
            title_register(handler, batch)
        elif values.get("view") == "image":
            evidence(handler, store, batch, key, int(values.get("page", "1")))
        elif values.get("view") == "evidence":
            store.item_path(batch, key)
            page = int(values.get("page", "1"))
            if not 1 <= page <= MAX_PAGES:
                raise ValueError("Choose an available PDF page.")
            html = (f'<a href="{esc(route(file=key))}">Return to review</a>'
                    f'<h1>Original PDF page {page}</h1><img alt="Original PDF page {page}" '
                    f'src="{esc(route(file=key, view="image", page=page))}">')
            for label, number in (("Previous page", page - 1), ("Next page", page + 1)):
                if 1 <= number <= MAX_PAGES:
                    html += f'<p><a href="{esc(route(file=key, view="evidence", page=number))}">{label}</a></p>'
            handler.page("Original PDF page", html)
        elif key:
            row_page(handler, store, batch, key)
        else:
            overview(handler, store, batch)
        return
    batch = store.collection_batch(values.get("batch", ""))
    if values.get("previous_source"):
        render_review(handler, store, batch, key, values, review_type=SheetReview)
        return
    if action == "stage":
        store.stage_row(batch["id"], key, values["candidate"], values.get("template", ""))
    elif action == "stage-next":
        from .document_batches import MAX_FILES

        staged = 0
        for key, row in batch["items"].items():
            if row["state"] != "matched":
                continue
            try:
                store.stage_row(batch["id"], key, row["selected"])
                staged += 1
            except ValueError as error:
                overview(handler, store, store.load(), f"Staged or reused {staged} rows. {row['cell']} needs review. {error}")
                return
            if staged == MAX_FILES:
                break
    elif action == "start":
        if values.get("probe") == "yes":
            probe_pdf_tools(ocr_language=values.get("ocr", ""))
            overview(handler, store, batch, "The isolated PDF tool check passed.")
            return
        store.start(batch["id"], ocr_language=values.get("ocr", ""))
    elif action == "retry":
        store.verify(batch, key)
        store.start(batch["id"], retry=key)
    elif action == "cancel":
        store.cancel(batch["id"])
    elif action == "skip":
        store.skip_row(batch["id"], key)
    elif action == "recover":
        store.recover_row(batch["id"], key)
    elif action == "confirm":
        store.confirm(batch["id"], key, values)
    elif action == "archive":
        store.archive_batch(batch["id"])
    else:
        raise ValueError("Choose an available spreadsheet review action.")
    handler.redirect(PAGE)
