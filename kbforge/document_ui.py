"""Keep the document queue and its review actions under Import article."""

import base64
import json
from uuid import uuid4
from urllib.parse import urlencode

from .docx import converter_path
from .document_batches import ACTIVE, RETRYABLE, DocumentBatch
from .docx_tables import TABLE_LOSS, TABLE_PLACEHOLDER
from .importing import (MAX_MARKDOWN, MAX_SOURCE, confirmation_record, install_import, owns_import_lock,
                        recover_import_confirmation)
from .management import ImportSession, hidden, options
from .publishing import article_url, esc
from .pdf_import import OCR_LANGUAGES, ocr_tools, text_tools
from .repository import write_json
from .workspace_ui import alert, checkbox

URL = "/import/documents"
LABELS = {"queued": "Queued", "running": "Converting", "stopping": "Cancelling", "ready": "Ready for review",
          "interrupted": "Interrupted", "cancelled": "Cancelled", "failed": "Conversion failed"}
TABLE_ACK = "I acknowledge that some original table contents could not be recovered."
PDF_ACK = "I acknowledge the missing or uncertain content in this PDF proposal."


def table_review_status(item, source):
    if "table_review" in item:
        return item["table_review"]
    # Proposals saved by the old converter can already contain a dropped table.
    return TABLE_LOSS if any(TABLE_PLACEHOLDER.search(data) for data in source.editions.values()) else ""


def open_batch(handler):
    manager = getattr(handler.server, "collection_manager", None)
    scope = manager.scope if manager else None
    return DocumentBatch(handler.repo.root, profile=scope / ".docx-staging" if scope else None)


def batch_url(batch, key="", *, watch=False):
    params = {"batch": batch["id"]}
    if key:
        params["file"] = key
    if watch:
        params["watch"] = "yes"
    return URL + "?" + urlencode(params)


def action_form(handler, batch, action, label, *, key="", confirm=""):
    fields = hidden("batch", batch["id"]) + hidden("action", action)
    if key:
        fields += hidden("file", key)
    if confirm:
        fields += checkbox("confirm", confirm, control_id="docx-clear-confirm", risk="override")
    return (f'<form method="post" action="{URL}">{handler.form_token()}{fields}'
            f'<button type="submit" class="secondary">{esc(label)}</button></form>')


def conversion_form(handler, batch):
    queued = any(item["state"] == "queued" for item in batch["items"].values())
    eligible = [item for item in batch["items"].values() if item["state"] == "queued" or item["state"] in RETRYABLE]
    if not eligible:
        return ""
    ocr = ""
    if any(item["name"].lower().endswith(".pdf") for item in eligible):
        selected = options(OCR_LANGUAGES.items(), batch.get("ocr_language", ""))
        ocr = (f'<label for="document-ocr">Local OCR for PDF scan pages</label>'
               f'<select id="document-ocr" name="ocr_language">{selected}</select>')
        if not all(ocr_tools().values()):
            ocr += '<p role="status">OCR requires local Tesseract and Poppler’s pdftoppm on the workspace host.</p>'
    start = '<button type="submit" class="secondary">Start queued conversions</button>' if queued else ""
    return (f'<form id="document-conversion" method="post" action="{URL}">'
            f'{handler.form_token()}{hidden("batch", batch["id"])}{hidden("action", "start")}'
            f'{ocr}{start}</form>')


def batch_page(handler, values):
    store = open_batch(handler)
    batch = store.mark_interrupted()
    if values.get("status") == "yes":
        snapshot = {key: item["state"] for key, item in batch.get("items", {}).items()}
        handler.send_content(json.dumps(snapshot), content_type="application/json")
    elif key := values.get("file"):
        batch = store.select(values.get("batch", ""), key)
        render_review(handler, store, batch, key)
    else:
        render_batch(handler, store, batch, watch=values.get("watch") == "yes")


def render_batch(handler, store, batch, *, watch=False):
    rows = []
    active = False
    blocked = ""
    controls = ""
    if batch:
        items = batch["items"]
        for key, item in items.items():
            state = item["state"]
            active |= state in ACTIVE
            result = confirmation_record(store.receipt(batch, key))
            label = LABELS[state]
            if result.get("status") == "committed":
                label = f"Applied to {result['article_id']}"
                url = article_url(handler.repo.article_path(result["article_id"], result["language"]))
                control = f'<a href="{esc(url)}">Open article</a>'
                if owns_import_lock(handler.repo, result):
                    control += action_form(handler, batch, "recover", "Check confirmation outcome", key=key)
            elif result.get("status") in ("applying", "checking"):
                label = "Confirmation interrupted"
                control = action_form(handler, batch, "recover", "Check confirmation outcome", key=key)
            elif state == "ready":
                if item.get("table_review"):
                    label = ("Table content missing" if item["table_review"] == TABLE_LOSS
                             else "Ready for table review")
                if item.get("pdf_loss"):
                    label = "Check PDF conversion"
                control = f'<a href="{esc(batch_url(batch, key))}">Review</a>'
            elif state in RETRYABLE:
                control = (f'<button type="submit" class="secondary" form="document-conversion" '
                           f'name="retry" value="{esc(key)}">Retry file</button>')
            elif state in ("queued", "running"):
                control = action_form(handler, batch, "cancel", "Cancel file", key=key)
            else:
                control = ""
            message = f"<p>{esc(item['message'])}</p>" if item.get("message") else ""
            rows.append(f'<tr><th scope="row">{esc(item["name"])}</th><td>{esc(label)}{message}</td><td>{control}</td></tr>')
        if key := batch.get("selected"):
            if items[key]["state"] == "ready" and not store.receipt(batch, key).exists():
                controls += f'<a class="button secondary" href="{esc(batch_url(batch, key))}">Resume last review</a>'
        controls += conversion_form(handler, batch)
        if active or any(item["state"] == "queued" for item in items.values()):
            controls += action_form(handler, batch, "cancel", "Cancel pending conversions")
        if not active:
            blocked = ('<details class="review-section"><summary>Clear saved batch</summary><div class="review-body">'
                       '<p>This removes the staged files and review notes. Applied articles stay in the collection.</p>'
                       + action_form(handler, batch, "discard", "Clear batch",
                                     confirm="Remove staged files and review notes") + '</div></details>')
    unavailable = ""
    if not converter_path():
        unavailable += '<p role="status">DOCX conversion requires local Pandoc on the workspace host.</p>'
    if not all(text_tools().values()):
        unavailable += '<p role="status">PDF conversion requires local Poppler tools on the workspace host.</p>'
    progress = ""
    if batch and (active or watch):
        snapshot = json.dumps({key: item["state"] for key, item in batch["items"].items()}, sort_keys=True)
        progress = f'<p data-document-progress="{esc(snapshot)}" role="status">Checking conversion progress…</p>'
    contents = (f'<div class="table-wrap"><table><thead><tr><th scope="col">Document</th><th scope="col">Status</th>'
                f'<th scope="col">Action</th></tr></thead><tbody>{"".join(rows)}</tbody></table></div>'
                if rows else '<p>No documents are staged.</p>')
    handler.page("Document batch", f"""
<nav class="editor-breadcrumb" aria-label="Breadcrumb"><a href="/import">Import article</a><span aria-hidden="true">/</span> Document batch</nav>
<h1>Document batch</h1>
<p>Stage up to 10 DOCX or PDF files, 16 MiB per file and 80 MiB total. Conversion runs locally, one file at a time.</p>
{unavailable}
<form class="panel" data-document-upload>
{handler.form_token()}
<label for="document-files">DOCX or PDF files</label>
<input id="document-files" type="file" accept=".docx,.pdf" multiple required>
<button type="submit">Add to batch</button>
<a href="{URL}" class="button secondary">Refresh batch</a>
<p role="status" data-document-upload-status></p>
<noscript><p>Enable JavaScript to stage files from this browser.</p></noscript>
</form>
<section class="panel"><h2>Saved batch</h2>
<p>Open each converted file to review its Markdown and confirm a draft or article update.</p>
{progress}{contents}<div class="actions">{controls}</div></section>
{blocked}<script src="/document-import.js" defer></script>""")


class SavedReview:
    url = URL
    new_only = False
    reason_required = False

    def __init__(self, store, batch, key, previous, table_review):
        self.store = store
        self.batch = batch
        self.key = key
        self.previous = previous
        self.generation = ""
        self.table_review = table_review
        self.pdf_loss = batch["items"][key].get("pdf_loss", False)

    def save(self, session, values, form_errors):
        self.generation = uuid4().hex
        raw = {key: value for key, value in values.items() if key not in
               {"_token", "batch", "file", "review_generation", "action", "plan_signature"}} if form_errors else {}
        data = {"generation": self.generation, "options": session.options,
                "raw": raw, "signature": session.signature, "destination": session.destination_fingerprint}
        if len(json.dumps(data, ensure_ascii=False).encode("utf-8")) > 1280 * 1024:
            raise ValueError("The saved document review is too large. Shorten its Markdown or metadata.")
        self.store.save_review(self.batch["id"], self.key, self.previous, data)

    def fields(self):
        return (hidden("batch", self.batch["id"]) + hidden("file", self.key)
                + hidden("review_generation", self.generation))

    def details(self):
        item = self.batch["items"][self.key]
        warnings = "".join(f"<li>{esc(message)}</li>" for message in item["warnings"])
        table_notice = ""
        if self.table_review == TABLE_LOSS:
            table_notice = alert("Some original table contents could not be recovered. Compare this proposal with the Word "
                                 "document and supply any missing content before confirming.", "warning")
        elif self.table_review:
            table_notice = alert("Complex tables were converted to readable text in row and cell order. Check the "
                                 "layout and cell values against the Word document.", "warning")
        pdf_notice = (alert("Some PDF content is missing or uncertain. Compare the listed pages against the original "
                            "and supply missing content before confirming.", "warning") if self.pdf_loss else "")
        return (f'<p><strong>{esc(item["name"])}</strong></p>'
                '<p>Use Save review and refresh preview to keep your changes for a later session.</p>'
                + table_notice + pdf_notice + (f'<ul>{warnings}</ul>' if warnings else ""))

    def loss_acknowledgment(self):
        if self.table_review == TABLE_LOSS:
            return checkbox("ack_table_loss", TABLE_ACK, control_id="docx-table-loss", risk="override")
        if self.pdf_loss:
            return checkbox("ack_pdf_loss", PDF_ACK, control_id="pdf-text-loss", risk="override")
        return ""


def render_review(handler, store, batch, key, values=None, notice="", *, review_type=SavedReview):
    if store.receipt(batch, key).exists():
        handler.redirect(review_type.url)
        return
    source = store.source(batch, key)
    review = store.review(batch, key)
    generation = review.get("generation", "")
    if values is not None and values.get("review_generation") != generation:
        raise ValueError("A review was saved in another tab. Reopen this file before saving changes.")
    if values is None:
        values = review.get("raw", {})
    if (len(values.get("body_0", "").encode("utf-8")) > MAX_MARKDOWN
            or len(values.get("metadata_0", "").encode("utf-8")) > 64 * 1024):
        raise ValueError("Keep review Markdown under 512 KiB and metadata under 64 KiB.")
    session = ImportSession({"source.md": source}, float("inf"), key="source.md" if review else "",
                            options=review.get("options", {}))
    durable = review_type(store, batch, key, generation, table_review_status(batch["items"][key], source))
    handler.render_import("", session, values, notice, durable=durable)


def confirm_review(handler, store, batch, key, values):
    if values.get("confirm") != "yes":
        raise ValueError("Review the file and select the confirmation checkbox.")
    try:
        with store.state_lock():
            batch = store.collection_batch(batch["id"])
            confirmation = store.receipt(batch, key)
            if confirmation.exists():
                handler.redirect(URL)
                return
            review = store.review(batch, key)
            if (values.get("review_generation") != review.get("generation") or not review.get("signature")
                    or values.get("plan_signature") != review["signature"]):
                raise ValueError("The preview changed. Reopen the review before confirming.")
            source = store.source(batch, key)
            if table_review_status(batch["items"][key], source) == TABLE_LOSS and values.get("ack_table_loss") != "yes":
                raise ValueError("Acknowledge the missing DOCX table contents before confirming this import.")
            if batch["items"][key].get("pdf_loss") and values.get("ack_pdf_loss") != "yes":
                raise ValueError("Acknowledge the missing or uncertain PDF content before confirming this import.")
            install_import(handler.repo, source, expected=review["signature"], expected_destination=review["destination"],
                           separate=values.get("separate") == "yes", confirmation=confirmation, **review["options"])
    except ValueError as error:
        if store.receipt(batch, key).exists():
            handler.redirect(URL)
        else:
            render_review(handler, store, batch, key, notice=str(error))
        return
    handler.redirect(URL)


def batch_action(handler, values):
    store = open_batch(handler)
    action = values.get("action", "review")
    if action == "upload":
        encoded = values.get("file_data", "")
        if len(encoded) > (MAX_SOURCE * 4 // 3 + 4):
            raise ValueError("Choose a DOCX or PDF up to 16 MiB.")
        result = store.upload(values.get("filename", ""), base64.b64decode(encoded, altchars=b"-_", validate=True))
        handler.send_content(result, content_type="text/plain; charset=utf-8")
        return
    batch_id, key = values.get("batch", ""), values.get("file", "")
    batch = store.collection_batch(batch_id)
    if action in ("start", "retry"):
        store.mark_interrupted()
        store.start(batch_id, values.get("retry", key if action == "retry" else ""),
                    ocr_language=values.get("ocr_language"))
        handler.redirect(batch_url(batch, watch=True))
        return
    if action == "cancel":
        store.cancel(batch_id, key)
    elif action == "discard" and values.get("confirm") == "yes":
        store.discard(batch_id, handler.repo)
    elif action == "confirm":
        confirm_review(handler, store, batch, key, values)
        return
    elif action == "recover":
        with store.state_lock():
            confirmation = store.receipt(store.collection_batch(batch_id), key)
            if not recover_import_confirmation(handler.repo, confirmation):
                # An uninstalled confirmation needs a fresh per-file review.
                path = confirmation.parent / "review.json"
                review = confirmation_record(path)
                review.update(generation=uuid4().hex, signature="", destination="")
                write_json(path, review)
    elif action == "review":
        render_review(handler, store, batch, key, values)
        return
    else:
        raise ValueError("Choose and confirm a document batch action.")
    handler.redirect(URL)
