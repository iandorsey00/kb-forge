"""Workspace screens for exporting and reviewing revision proposals."""

import base64
from collections import Counter
from difflib import unified_diff
from urllib.parse import urlencode

from . import revision_proposals as proposals
from .importing import MAX_SOURCE
from .management import hidden
from .publishing import esc
from .repository import parse_article
from .workspace_ui import alert, checkbox, display_date

PAGE = "/revision-proposals"
EXPORT = PAGE + "/export"
DOWNLOAD = PAGE + "/download"
STATUSES = {"pending": "Pending review", "approved": "Approved", "rejected": "Rejected", "applied": "Applied"}


def review_url(batch_id, article_id=""):
    query = {"batch": batch_id}
    if article_id:
        query["article"] = article_id
    return PAGE + "?" + urlencode(query)


def batch_fields(handler, batch):
    return handler.form_token() + hidden("batch", batch["id"]) + hidden("generation", batch["generation"])


def diff_html(original, proposed):
    before, after = original.splitlines(keepends=True), proposed.splitlines(keepends=True)
    if len(before) + len(after) > 12000:
        return (f'<details open><summary>Exported Markdown</summary><pre>{esc(original)}</pre></details>'
                f'<details open><summary>Proposed Markdown</summary><pre>{esc(proposed)}</pre></details>')
    lines = unified_diff(before, after, fromfile="Exported Markdown", tofile="Proposed Markdown")
    content = []
    for index, line in enumerate(lines):
        tone = ""
        if index >= 2 and line.startswith("+"):
            tone = ' class="proposal-added"'
        elif index >= 2 and line.startswith("-"):
            tone = ' class="proposal-removed"'
        escaped = esc(line.removesuffix("\n"))
        content.append(f"<span{tone}>{escaped}</span>")
        if not line.endswith("\n"):
            content.append('<span class="muted">\\ No newline at end of file</span>')
    return '<pre class="proposal-diff" tabindex="0" aria-label="Markdown diff">' + "".join(content) + "</pre>"


class ProposalPages:
    def proposal_page(self, values):
        if batch_id := values.get("batch"):
            batch, _ = proposals.read_batch(self.repo, batch_id)
            if article_id := values.get("article"):
                self.proposal_detail(batch, article_id)
            else:
                self.proposal_batch(batch)
            return

        ids = proposals.batch_ids(self.repo)
        offset = int(values.get("offset", "0"))
        if offset < 0:
            raise ValueError("Choose a valid page of saved batches.")
        rows = []
        for batch_id in ids[offset:offset + 20]:
            batch, _ = proposals.read_batch(self.repo, batch_id)
            if batch["stage"] == "exported":
                status = "Awaiting ZIP"
            else:
                counts = Counter(article["decision"] for article in batch["articles"].values())
                status = " · ".join(f"{counts[key]} {label.lower()}" for key, label in STATUSES.items() if counts[key])
            date = display_date(batch["created"], time=True)
            rows.append(f'<li class="timeline-row"><div><a href="{review_url(batch_id)}">Batch {batch_id[:8]}</a>'
                        f'<p class="muted">{esc(date)} · {len(batch["articles"])} articles</p></div>'
                        f'<span>{esc(status)}</span></li>')
        saved = f'<ul class="history-timeline">{"".join(rows)}</ul>' if rows else "<p>No saved batches on this page.</p>"
        pages = ""
        if offset:
            pages += f'<a href="{PAGE}?offset={max(0, offset - 20)}">Newer batches</a>'
        if offset + 20 < len(ids):
            pages += f'<a href="{PAGE}?offset={offset + 20}">Older batches</a>'
        contents_notice = '<p role="status">No static contents lists matched the cleanup.</p>' if values.get("contents") == "empty" else ""
        self.page("Revision proposals", f"""<h1>Revision proposals</h1>{contents_notice}
<section class="panel"><h2>Export Markdown</h2>
<p>Export language editions for an agent to edit, then upload the edited ZIP for review.</p>
<form method="post" action="{EXPORT}" class="toolbar">{self.form_token()}{hidden("scope", "all")}
<button type="submit">Export all editions</button><a href="/catalog">Select editions in the Catalog</a></form>
<p class="muted">The full export includes drafts and retired editions. Keep the ZIP with the source collection.</p></section>
<section class="panel"><h2>Static contents cleanup</h2>
<p>Review proposed removals of copied contents lists from Article editions.</p>
<form method="post" action="{PAGE}">{self.form_token()}{hidden("action", "contents")}
<button class="secondary" type="submit">Preview contents cleanup</button></form></section>
<section class="panel"><h2>Saved batches</h2>{saved}<div class="toolbar">{pages}</div></section>""")

    def proposal_export(self, values):
        with self.server.write_lock:
            batch_id, data = proposals.create_export(self.repo, values.get("edition", []),
                                                     all_editions=values.get("scope") == "all")
        self.send_proposal_zip(batch_id, data)

    def proposal_download(self, values):
        batch_id = values.get("batch", "")
        batch, _ = proposals.read_batch(self.repo, batch_id)
        self.send_proposal_zip(batch_id, proposals.export_zip(batch, proposals.batch_path(self.repo, batch_id).parent))

    def send_proposal_zip(self, batch_id, data):
        self.send_content(data, content_type="application/zip",
                          disposition=f'attachment; filename="revision-proposals-{batch_id[:8]}.zip"')

    def proposal_batch(self, batch, *, issues=(), note=""):
        batch_id = batch["id"]
        title = f"Revision batch {batch_id[:8]}"
        fields = batch_fields(self, batch)
        scope = ""
        if batch["stage"] == "exported":
            editions = sum(len(article["editions"]) for article in batch["articles"].values())
            scope = f"""<section class="panel"><h2>Import edited Markdown</h2>
<p>{editions} language editions exported. Edit only the Markdown bodies. Keep the filenames and manifest.
Keep the <code>markdown</code> folder beside <code>manifest.json</code> when you ZIP them. You may omit unchanged Markdown files.</p>
<p><a href="{DOWNLOAD}?batch={batch_id}">Download this export again</a></p>
<form method="post" action="{PAGE}" data-import-upload="Staging proposals…">{fields}
{hidden("action", "upload")}{hidden("filename", "")}{hidden("file_data", "")}
<label for="proposal-zip">Edited Markdown ZIP</label><input id="proposal-zip" type="file" accept=".zip" required>
<p role="status" data-import-status></p><button type="submit">Upload for review</button>
<noscript><p>Enable JavaScript to upload a ZIP.</p></noscript></form></section>"""
        else:
            rows = []
            counts = Counter(article["decision"] for article in batch["articles"].values())
            for article_id, article in sorted(batch["articles"].items()):
                languages = ", ".join(sorted(article["editions"]))
                url = esc(review_url(batch_id, article_id))
                rows.append(f'<li class="timeline-row"><div><a href="{url}">{esc(article["title"])}</a>'
                            f'<p class="muted">{esc(article_id)} · {esc(languages)}</p></div>'
                            f'<span class="status-chip">{STATUSES[article["decision"]]}</span></li>')
            counts_text = " · ".join(f"{counts[key]} {label.lower()}" for key, label in STATUSES.items())
            scope = f'<section class="panel"><h2>Review articles</h2><p>{esc(counts_text)}</p><ul class="history-timeline">{"".join(rows)}</ul></section>'
            if approved := counts["approved"]:
                required = " required" if self.repo.config.get("workspace", {}).get("require_revision_note") is True else ""
                label = f"Apply {approved} approved " + ("article" if approved == 1 else "articles")
                scope += f"""<section class="panel"><h2>Apply approved revisions</h2>
<p>KB Forge checks for conflicts again before saving. Publish from Publication manager when the revisions are ready for readers.</p>
<form method="post" action="{PAGE}">{fields}{hidden("action", "apply")}
<label>Revision note <input type="text" name="note" maxlength="240" value="{esc(note)}"{required}></label>
<button type="submit">{label}</button></form></section>"""
        errors = ""
        if issues:
            items = "".join(f'<li><a href="{esc(review_url(batch_id, article_id))}">{esc(article_id)}</a>'
                            f' · {esc(message)}</li>' for article_id, message in issues)
            errors = (f'<section class="notice notice-error" role="alert"><h2>Revisions blocked</h2>'
                      f'<p>No approved revisions were applied. Review the articles below.</p><ul>{items}</ul></section>')
        remove = checkbox("confirm", "Delete this saved batch and its review decisions",
                          control_id="delete-proposal-batch", risk="danger")
        self.page(title, f"""<p><a href="{PAGE}">All revision batches</a></p><h1>{title}</h1>{errors}{scope}
<details class="panel"><summary>Delete saved batch</summary>
<p>Applied revisions remain in the collection and its revision history.</p>
<form method="post" action="{PAGE}">{fields}{hidden("action", "discard")}
{remove}<button type="submit" class="secondary">Delete batch</button></form></details>""", 409 if issues else 200)

    def proposal_detail(self, batch, article_id):
        article = batch["articles"].get(article_id)
        if not article or batch["stage"] != "review":
            raise ValueError("Choose an article with a saved proposal.")
        batch_id = batch["id"]
        decision = article["decision"]
        folder = proposals.batch_path(self.repo, batch_id).parent
        originals, proposed = proposals.review_editions(folder, article_id, article)
        conflict = ""
        if decision != "applied":
            conflict = proposals.article_conflict(self.repo, article_id, article)
        findings = ""
        comparisons = []
        for language, edition in sorted(article["editions"].items()):
            _, original = parse_article(originals[language])
            comparison = diff_html(original, proposed[language])
            comparisons.append(f'<section class="panel"><h2>{esc(language)}</h2>'
                               f'<p class="muted">Exported revision {edition["revision"]}</p>{comparison}</section>')
        blocking = False
        if conflict:
            findings = alert(conflict, "warning", role="alert")
        elif decision != "applied":
            changes = proposals.prepare_editions(self.repo, article_id, originals, proposed)
            relatives = {path.relative_to(self.repo.root).as_posix() for path in changes}
            messages = []
            for severity, relative, message in proposals.validate_editions(self.repo, changes, include_other_editions=True):
                if relative in relatives or (severity == "Warning" and message.startswith("Translation is outdated")):
                    blocking |= severity == "Error"
                    messages.append(f'<li>{esc(severity)} · {esc(relative.rsplit("/", 1)[-1])} · {esc(message)}</li>')
            if messages:
                findings = f'<section class="panel"><h2>Validation findings</h2><ul>{"".join(messages)}</ul></section>'
        controls = ""
        if decision != "applied":
            buttons = ""
            if decision != "approved" and not conflict and not blocking:
                buttons += '<button type="submit" name="decision" value="approved">Approve article</button>'
            if decision != "rejected":
                buttons += '<button type="submit" name="decision" value="rejected" class="secondary">Reject article</button>'
            if decision != "pending":
                buttons += '<button type="submit" name="decision" value="pending" class="secondary">Mark as pending review</button>'
            controls = f"""<form method="post" action="{PAGE}" class="toolbar">
{batch_fields(self, batch)}{hidden("article", article_id)}{hidden("action", "decide")}{buttons}</form>"""
        next_pending = next((key for key, row in sorted(batch["articles"].items())
                             if key != article_id and row["decision"] == "pending"), "")
        next_link = (f'<a href="{esc(review_url(batch_id, next_pending))}">Next pending article</a>' if next_pending else "")
        title = article["title"]
        self.page(f"Review proposal for {article_id}", f"""<p><a href="{review_url(batch_id)}">Back to batch</a></p>
<h1>{esc(title)}</h1><p>{esc(article_id)} · <span class="status-chip" role="status">{STATUSES[decision]}</span></p>
{findings}{"".join(comparisons)}{controls}<div class="toolbar">{next_link}</div>""")

    def proposal_action(self, values):
        batch_id = values.get("batch", "")
        generation = values.get("generation", "")
        article_id = values.get("article", "")
        action = values.get("action")
        try:
            with self.server.write_lock:
                if action == "contents":
                    batch_id = proposals.propose_contents_cleanup(self.repo)
                    return self.redirect(review_url(batch_id) if batch_id else f"{PAGE}?contents=empty")
                if action == "upload":
                    encoded = values.get("file_data", "")
                    if len(encoded) > MAX_SOURCE * 4 // 3 + 4:
                        raise ValueError("Choose a proposal ZIP up to 16 MiB.")
                    data = base64.b64decode(encoded, altchars=b"-_", validate=True)
                    proposals.stage_upload(self.repo, batch_id, generation, data)
                elif action == "decide":
                    proposals.decide(self.repo, batch_id, generation, article_id, values.get("decision", ""))
                elif action == "apply":
                    note = values.get("note", "").strip()[:240]
                    proposals.apply_approved(self.repo, batch_id, generation, note)
                elif action == "discard" and values.get("confirm") == "yes":
                    proposals.discard(self.repo, batch_id, generation)
                else:
                    raise ValueError("Choose an available revision batch action.")
        except proposals.ReviewBlocked as error:
            batch, _ = proposals.read_batch(self.repo, batch_id)
            self.proposal_batch(batch, issues=error.issues, note=note)
            return
        self.redirect(PAGE if action == "discard" else review_url(batch_id, article_id))
