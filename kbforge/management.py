"""Collection management pages for the workspace handler."""

import base64
from dataclasses import dataclass, field
from difflib import unified_diff
from itertools import islice
import json
from pathlib import Path
from secrets import token_urlsafe
from tempfile import TemporaryDirectory
from time import monotonic
from urllib.parse import urlencode

from .authoring_spec import authoring_spec
from .diagrams import diagram_status
from .importing import (
    MAX_SOURCE, Source, inspect_import, install_import, load_sources, mapped_editions, portable_markdown, recommended_matches,
)
from .lifecycle import apply_lifecycle, lifecycle_preview, list_trash
from .publishing import article_url, branded_article, esc, render_body
from .repository import LIST_FIELDS, TOKEN, load_article, read_mapping
from .workspace_ui import action_menu, alert, checkbox, classification_control, custom_control, read_classification


@dataclass
class ImportSession:
    sources: dict
    until: float
    key: str = ""
    options: dict = field(default_factory=dict)
    signature: str = ""
    destination_fingerprint: str = ""
    redirect: str = ""


def hidden(name, value):
    return f'<input type="hidden" name="{esc(name)}" value="{esc(value)}">'


def options(values, current):
    return "".join(f'<option value="{esc(value)}"'
                   f'{" selected" if value == current else ""}>{esc(label)}</option>'
                   for value, label in values)


def table(headers, entries):
    head = "".join(f"<th scope=\"col\">{esc(label)}</th>" for label in headers)
    rows = "".join("<tr>" + "".join(f"<td>{esc(item)}</td>" for item in row) + "</tr>"
                   for row in entries)
    return (f'<div class="table-wrap" tabindex="0" aria-label="{esc(headers[0])} table">'
            f"<table><thead><tr>{head}</tr></thead><tbody>{rows}</tbody></table></div>")


def section(title, body, *, expanded=False):
    return (f'<details class="review-section"{" open" if expanded else ""}><summary>{esc(title)}</summary>'
            f'<div class="review-body">{body}</div></details>')


def brief_value(value):
    if value is None:
        return "—"
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    return text if len(text) <= 180 else text[:179] + "…"


def proposal_details(repo, plan, source):
    states, changes = [], []
    for language, (metadata, body) in plan.editions.items():
        path = repo.article_path(plan.article_id, language) if TOKEN.fullmatch(plan.article_id) else None
        revision = metadata.get("revision", "—")
        progress = f"Revision {revision}"
        if plan.mode == "update" and path and path.is_file():
            old, old_body = load_article(path)
            if old.get("revision") != revision:
                progress = f"Revision {old.get('revision', '—')} → {revision}"
            pairs = [(key, brief_value(old.get(key)), brief_value(metadata.get(key)))
                     for key in sorted(old.keys() | metadata.keys())
                     if old.get(key) != metadata.get(key) and key != "updated_on"]
            fields = table(("Field", "Saved", "Proposed"), pairs) if pairs else ""
            markdown = ""
            if old_body != body:
                comparison = unified_diff(old_body.splitlines()[:250], body.splitlines()[:250],
                                          fromfile="Saved Markdown", tofile="Incoming Markdown", lineterm="")
                lines = list(islice(comparison, 111))
                note = ("<p>Showing up to 250 lines from each edition and 110 diff lines.</p>"
                        if max(old_body.count("\n"), body.count("\n")) >= 250 or len(lines) > 110 else "")
                diff = esc("\n".join(lines[:110])) if lines else "Changes occur after the displayed lines."
                markdown = f'<details><summary>Markdown changes</summary>{note}<pre>{diff}</pre></details>'
            changes.append(f'<h3>{esc(language)}</h3>{fields}{markdown}'
                           + ("<p>Edition metadata and Markdown are unchanged.</p>" if not (fields or markdown) else ""))
        elif plan.mode == "update":
            changes.append(f'<h3>{esc(language)}</h3><p>Add a new language edition.</p>')
        states.append(f'<li><strong>{esc(language)}</strong> {esc(progress)} '
                      f'<span class="badge">{esc(str(metadata.get("status", "—")).title())}</span></li>')
    if plan.mode == "update" and TOKEN.fullmatch(plan.article_id):
        folder = repo.path("articles", plan.article_id)
        assets = []
        for name, data in source.assets.items():
            path = folder / "assets" / name
            if not path.is_file():
                assets.append((name, "Add"))
            elif path.stat().st_size != len(data) or path.read_bytes() != data:
                assets.append((name, "Replace"))
        if assets:
            changes.append(table(("Asset", "Proposed action"), assets))
        changes.append("<p>Other editions and assets stay in the article. A material update saves a recovery snapshot.</p>")
    return (f'<ul class="edition-states">{"".join(states)}</ul>' if states else "", "".join(changes))



class Management:
    def local_sheet_import(self):
        from .source_catalog_ui import private_source_workspace

        return private_source_workspace(self)

    def spreadsheet_batch(self, values):
        from .spreadsheet_ui import spreadsheet_page

        spreadsheet_page(self, values)

    def document_batch_page(self, values):
        from .document_ui import batch_page

        batch_page(self, values)

    def document_batch_action(self, values):
        from .document_ui import batch_action

        batch_action(self, values)

    def import_start(self, _):
        self.page("Import article", f"""<div class="create-page"><h1>Import article</h1>
<p>Select a Markdown file or ZIP up to 16 MiB. To import an article directory, ZIP it or use the command line.</p>
<form class="panel" data-import-upload action="/import" method="post">
{self.form_token()}{hidden("file_data", "")}{hidden("filename", "")}
<label for="import-file">Source file</label>
<input id="import-file" type="file" accept=".md,.zip" required>
<p role="status" data-import-status></p>
<button type="submit">Inspect source</button><a class="button secondary" href="/catalog">Cancel</a>
<noscript><p>Enable JavaScript to upload here or use the command line.</p></noscript></form>
<p><a href="/import/documents">Convert or resume a document batch</a></p>
{'<p><a href="/import/spreadsheet">Review spreadsheet-linked PDFs</a></p>' if self.local_sheet_import() else ''}
<p>For a reviewed transfer into another collection, use <code>python -m kbforge transfer --help</code>.</p>
<p><a href="/revision-proposals">Import or resume a revision proposal batch</a></p></div>""")

    def import_sessions(self):
        stages = self.server.__dict__.setdefault("import_sessions", {})
        for token in list(stages):
            if stages[token].until < monotonic():
                del stages[token]
        return stages

    def import_progress(self, values):
        with self.server.write_lock:
            stages = self.import_sessions()
            token = values.get("stage", "")
            if values.get("file_data"):
                raw = values["file_data"]
                if len(raw) > (MAX_SOURCE * 4 // 3 + 4):
                    raise ValueError("Choose a file up to 16 MiB.")
                data = base64.b64decode(raw, altchars=b"-_", validate=True)
                token = token_urlsafe(24)
                sources = load_sources(filename=values.get("filename", ""), data=data)
                while len(stages) >= 3:
                    del stages[next(iter(stages))]
                stages[token] = ImportSession(sources, monotonic() + 1800)
            if token not in stages:
                raise ValueError("This import has expired. Open Import article and upload the source again.")
            session = stages[token]
            if values.get("action") == "cancel":
                del stages[token]
                self.redirect("/catalog")
                return
            if session.redirect:
                self.redirect(session.redirect)
                return
            if values.get("action") == "confirm":
                if values.get("confirm") != "yes":
                    raise ValueError("Review the import and select the confirmation checkbox.")
                if not session.signature or values.get("plan_signature") != session.signature:
                    self.render_import(token, session, {}, notice="The preview changed. No changes were applied. Refresh the preview before confirming.")
                    return
                try:
                    plan = install_import(self.repo, session.sources[session.key], expected=session.signature,
                                          expected_destination=session.destination_fingerprint,
                                          separate=values.get("separate") == "yes", **session.options)
                except ValueError as error:
                    self.render_import(token, session, {}, notice=str(error))
                    return
                first = next(iter(plan.editions))
                session.redirect = article_url(self.repo.article_path(plan.article_id, first))
                session.sources.clear()
                session.options.clear()
                self.redirect(session.redirect)
                return
            self.render_import(token, session, values)

    def render_import(self, token, session, values, notice="", *, durable=None):
        source_key = values.get("source", session.key or next(iter(session.sources)))
        if source_key not in session.sources:
            raise ValueError("Select an article from the ZIP.")
        source = session.sources[source_key]
        corrections = dict(session.options.get("corrections", {})) if source_key == session.key else {}
        form_errors = []
        for index, (name, data) in enumerate(source.editions.items()):
            if values.get("previous_source") != source_key or f"metadata_{index}" not in values:
                continue
            raw = values[f"metadata_{index}"]
            body = values.get(f"body_{index}", "").replace("\r\n", "\n").replace("\r", "\n")
            try:
                if len(raw.encode("utf-8")) > 65536:
                    raise ValueError("Keep metadata under 64 KiB.")
                metadata = read_mapping(raw)
                for key in ("title", "owner", "language", "type"):
                    metadata[key] = values.get(f"{key}_{index}", "").strip()
                for key in (*LIST_FIELDS, "related"):
                    name_key = f"{key}_{index}"
                    if name_key in values:
                        items = read_classification(values[name_key], label=self.field_label(key),
                                                    encoded=values.get("classification_format") == "json")
                        if items or key in metadata or key in portable_markdown(data)[0]:
                            metadata[key] = items
                if f"review_on_{index}" in values:
                    date_value = values[f"review_on_{index}"].strip()
                    if date_value:
                        metadata["review_on"] = date_value
                    else:
                        metadata.pop("review_on", None)
                custom = self.submitted_custom_metadata({f"custom.{key}": values[f"custom.{key}_{index}"]
                              for key in self.repo.custom_fields if f"custom.{key}_{index}" in values})
                for key, value in custom.items():
                    if value is None:
                        metadata.pop(key, None)
                    else:
                        metadata[key] = value
                corrections[name] = metadata, body
            except (ValueError, RecursionError) as error:
                form_errors.append((name, str(error)))
        mode = values.get("mode", session.options.get("mode", "new"))
        if durable and durable.new_only:
            mode = "new"
        if durable and mode not in ("new", "update"):
            raise ValueError("Choose Create draft or Update existing for a converted document.")
        target = values.get("update_target" if mode == "update" else "preserve_target",
                            session.options.get("target", "")).strip()
        auto_target = not session.key or source_key != session.key
        if not (durable and durable.new_only) and (recommended := values.get("choose_update")):
            mode, target = "update", recommended
        elif values.get("previous_source", source_key) != source_key:
            mode, target = "new", ""
        request = {"mode": mode, "target": target, "corrections": corrections}
        with TemporaryDirectory(prefix="kbforge-import-preview-") as staging:
            staged = Path(staging) / "preview"
            plan = inspect_import(self.repo, source, staged, **request)
            recommended = list(recommended_matches(plan.duplicates))
            if auto_target and mode == "new" and len(recommended) == 1 and not (durable and durable.new_only):
                mode, target = "update", recommended[0][0]
                request.update(mode=mode, target=target)
                staged = Path(staging) / "suggested"
                plan = inspect_import(self.repo, source, staged, **request)
            previews = []
            if plan.article_id and not any(level == "Error" for level, _, _ in plan.findings):
                for language, (metadata, body) in plan.editions.items():
                    path = self.repo.article_path(plan.article_id, language)
                    rendered = render_body(self.repo, path, body, lambda _: None, staged=staged)
                    previews.append(branded_article(self.repo, path, article=(metadata, body), rendered=rendered))
        session.key = source_key
        session.options = request
        session.signature = "" if form_errors or notice else plan.signature
        session.destination_fingerprint = plan.destination_fingerprint
        if durable:
            durable.save(session, values, form_errors)

        editors = []
        scanned = [(path, metadata, body) for path, metadata, body, error in self.repo.scan() if not error]
        suggestions = self.classification_suggestions(scanned)
        type_options = [("", "Select a type")] + [(kind, obj.get("label", kind))
                                                  for kind, obj in self.repo.templates.items()]
        languages = [("", "Select a language")] + [(lang, lang) for lang in self.repo.config["languages"]]
        for index, (name, contents) in enumerate(source.editions.items()):
            initial = mapped_editions(self.repo, Source({name: contents}, {}), {}, [])[0]
            original, body = corrections[name] if name in corrections else (
                next(iter(initial.values())) if initial else portable_markdown(contents)
            )
            basic = {key: original.get(key, "") for key in ("title", "owner", "language", "type")}
            controlled = (*LIST_FIELDS, "related", "review_on", *self.repo.custom_fields)
            additional = {key: value for key, value in original.items() if key not in basic and key not in controlled}
            metadata_text = json.dumps(additional, ensure_ascii=False, indent=2)
            if any(file == name for file, _ in form_errors):
                metadata_text = values[f"metadata_{index}"]
                basic = {key: values.get(f"{key}_{index}", "") for key in basic}
                body = values[f"body_{index}"]
            owner_control = classification_control(f"owner_{index}", "Owner", basic["owner"], suggestions["owner"],
                                                   form_id="import-settings", single=True)
            fields = [custom_control(f"review_on_{index}", "Next review date", "date",
                                     original.get("review_on", ""), form_id="import-settings")]
            fields.extend(classification_control(f"{key}_{index}", self.field_label(key), original.get(key, []),
                          suggestions[key], aliases=self.repo.category_aliases if key == "categories" else None,
                          form_id="import-settings") for key in (*LIST_FIELDS, "related"))
            fields.extend(custom_control(f"custom.{key}_{index}", definition.get("label", key), definition["type"],
                                         original.get(key, ""), form_id="import-settings")
                          for key, definition in self.repo.custom_fields.items())
            editors.append(f"""<details class="create-section"{' open' if form_errors else ''}><summary>{esc(name)}</summary>
<div class="create-fields">
<label>Title <input form="import-settings" name="title_{index}" value="{esc(basic['title'])}"></label>
{owner_control}
<label>Language <select form="import-settings" name="language_{index}">{options(languages, basic['language'])}</select></label>
<label>Document type <select form="import-settings" name="type_{index}">{options(type_options, basic['type'])}</select></label></div>
<div class="create-fields">{''.join(fields)}</div>
<details class="import-extra"><summary>Other metadata (JSON)</summary>
<label for="import-metadata-{index}" class="visually-hidden">Other metadata</label>
<textarea id="import-metadata-{index}" form="import-settings" name="metadata_{index}" rows="10" spellcheck="false">
{esc(metadata_text)}</textarea></details>
<label for="import-body-{index}">Markdown</label>
<textarea id="import-body-{index}" form="import-settings" name="body_{index}" rows="10">
{esc(body)}</textarea></details>""")
        candidates = {}
        for path, metadata, _, error in self.repo.scan():
            if not error:
                candidates.setdefault(path.parent.name, f"{path.parent.name} · {metadata.get('title', '')}")
        suggested_ids = [key for key, _ in recommended]
        candidate_order = sorted(candidates, key=lambda key: (key not in suggested_ids, key))
        candidate_options = options([("", "Select an article"), *((key, candidates[key]) for key in candidate_order)], target if mode == "update" else "")
        modes = [("new", "Import as new"), ("update", "Update existing"), ("preserve", "Preserve ID for migration")]
        if durable:
            modes = [("new", "Create draft")] if durable.new_only else [("new", "Create draft"), ("update", "Update existing")]
        findings = [*plan.findings, *(("Error", file, error) for file, error in form_errors)]
        errors = sum(level == "Error" for level, _, _ in findings)
        warnings = sum(level == "Warning" for level, _, _ in findings)
        summary = f"{errors} {'error' if errors == 1 else 'errors'}, {warnings} {'warning' if warnings == 1 else 'warnings'}"
        findings_html = table(("Level", "Edition", "Finding"), findings) if findings else alert("Validation passed.", "success")
        duplicates = ""
        if plan.duplicates:
            duplicates = section(f"Duplicate findings ({len(plan.duplicates)})", table(
                ("Article", "Reason"), [(key, "; ".join(reasons)) for key, reasons in plan.duplicates]
            ), expanded=mode != "update")
        recommendation = ""
        if durable and durable.new_only:
            recommendation = ""
        elif len(recommended) == 1:
            key, reasons = recommended[0]
            recommendation = alert(f"Recommended update: {key}. Evidence: {', '.join(reasons)}.")
            if mode != "update" or target != key:
                recommendation += f'<button class="secondary" name="choose_update" value="{esc(key)}">Review update to {esc(key)}</button>'
        elif len(recommended) > 1:
            recommendation = alert("Multiple articles match this import. Choose an update target after reviewing the evidence.", "warning")
        states, changes = proposal_details(self.repo, plan, source)
        changes_html = section("Before and after", changes, expanded=mode == "update") if changes else ""
        source_select = (
            f'<label>Source article <select name="source">{options([(item, item) for item in session.sources], source_key)}</select></label>'
            if len(session.sources) > 1 else hidden("source", source_key)
        )
        confirm = ""
        action = durable.url if durable else "/import"
        stage = durable.fields() if durable else hidden("stage", token)
        if session.signature and plan.permitted(separate=True):
            override = mode != "update" and bool(plan.duplicates)
            separate = checkbox("separate", "Authorize a separate copy despite the duplicate findings",
                                control_id="import-separate", risk="override") if override else ""
            if override and durable and durable.reason_required:
                separate += '<label>Reason to keep a separate draft <textarea name="separate_reason" maxlength="1000" required></textarea></label>'
            labels = {"new": ("Create new article", "Confirm the proposed new article"),
                      "update": ("Apply article update", "Confirm this update to the saved article"),
                      "preserve": ("Import with preserved ID", "Confirm this migration and ID")}
            button, label = labels[mode]
            if durable and mode == "new":
                button, label = "Create draft", "Confirm creation of this draft"
            acknowledgment = durable.loss_acknowledgment() if durable else ""
            confirm = f"""<form method="post" action="{action}" id="import-confirm">
{self.form_token()}{stage}{hidden("action", "confirm")}{hidden("plan_signature", session.signature)}
{acknowledgment}{checkbox("confirm", label, control_id="import-confirm-check")}{separate}
<button type="submit">{button}</button></form>"""
        mode_help = {
            "new": "Create a draft at revision 1 using the next available ID.",
            "update": "Retain the existing ID. Material changes advance its revision.",
            "preserve": "Retain the source ID and revision for a migration or restoration.",
        }
        breadcrumb = '<a href="/import">Import article</a>' if not durable else f'<a href="{action}">Import batch</a>'
        preserve_field = f'''<fieldset class="mode-fields" data-mode-fields="preserve"{'' if mode == 'preserve' else ' disabled'}>
<label>ID to preserve <input name="preserve_target" value="{esc(target if mode == 'preserve' else '')}" placeholder="Use the source ID"></label></fieldset>''' if not durable else ""
        review_actions = ('<button type="submit" class="secondary" form="import-settings" name="action" value="cancel" formnovalidate>Cancel import</button>'
                          if not durable else f'<a class="button secondary" href="{action}">Back to batch</a>')
        refresh = "Save review and refresh preview" if durable else "Refresh preview"
        self.page("Preview import", f"""<nav class="editor-breadcrumb" aria-label="Breadcrumb">{breadcrumb}<span aria-hidden="true">/</span> Review</nav>
<h1>Review import</h1>
{durable.details() if durable else ''}
{alert(notice, "error", role="alert") if notice else ''}
<div class="review-layout">
<section class="panel"><h2>Import setup</h2>
<form method="post" action="{action}" id="import-settings">
{self.form_token()}{stage}{hidden("previous_source", source_key)}
{source_select}
<label>Import mode <select name="mode">{options(modes, mode)}</select></label>
<p class="muted" data-import-mode-help>{esc(mode_help[mode])}</p>
<fieldset class="mode-fields" data-mode-fields="update"{'' if mode == 'update' else ' disabled'}>
<label>Article to update <select name="update_target">{candidate_options}</select></label></fieldset>
{preserve_field}
{recommendation}</form></section>
<section class="panel"><h2>Proposed result</h2>
<strong class="review-id">{esc(plan.article_id or 'Choose an ID')}</strong>{states}
<p class="muted">Preview leaves the ID registry untouched.</p>
{alert("No material changes. The revision will stay the same.", "success") if plan.unchanged else ''}
</section></div>
<div class="review-actions">
<div class="actions">
<button type="submit" class="secondary" form="import-settings">{refresh}</button>
{review_actions}
{confirm}
</div><p data-import-stale role="status" hidden>Settings changed. Refresh the preview to confirm these changes.</p>
</div>
{section(f"Validation · {summary}", findings_html, expanded=bool(errors))}
{duplicates}
{section('Metadata and Markdown', ''.join(editors), expanded=bool(errors))}
{changes_html}
{section('Rendered article', ''.join(previews), expanded=True) if previews else ''}
""", publication=True)

    def download_authoring_spec(self, values):
        locale = "zh-CN" if values.get("language") == "zh-CN" else "en-US"
        self.send_content(authoring_spec(self.repo, locale), content_type="text/markdown; charset=utf-8",
                          disposition=f'attachment; filename="kbforge-authoring-spec-v1-{locale}.md"')

    def trash_index(self, _):
        rows = []
        for article_id, title, count in list_trash(self.repo):
            target = f'/manage?{urlencode({"id": article_id})}&action='
            menu = action_menu("Manage trash", (), (("Permanently delete", target + "delete"),))
            rows.append(f'<li class="trash-item panel"><div><strong>{esc(title)}</strong>'
                        f'<p class="muted">{esc(article_id)} · {count} editions</p></div>'
                        f'<a class="button secondary" href="{esc(target + "restore")}">Restore</a>{menu}</li>')
        items = ('<ul class="trash-items">' + ''.join(rows) + '</ul>' if rows
                 else '<p class="empty-state">Trash is empty.</p>')
        self.page("Trash", f"<h1>Trash</h1><p>Trashed articles remain in collection backups.</p>{items}")

    def manage_article(self, values):
        article_id = values.get("id", "")
        action = values.get("action", "")
        plan = lifecycle_preview(self.repo, article_id, action)
        labels = {"trash": "Move to trash", "restore": "Restore article", "delete": "Permanently delete",
                  "retire": "Retire article", "reassign": "Assign next article ID"}
        assets = ", ".join(plan["assets"]) or "None"
        references = table(("Article", "Language", "Reference"),
                           [(key, language, ", ".join(kinds)) for key, language, kinds in plan["incoming"]])
        published = ", ".join(plan["publications"]) or "None detected"
        incomplete = (f'<p>Some editions could not be checked for links: {esc(", ".join(plan["unreadable"]))}.</p>'
                      if plan["unreadable"] else "")
        changes = (f'<p>Proposed new ID <strong>{esc(plan["new_id"])}</strong>. Files to update:</p><ul>'
                   + "".join(f"<li>{esc(file)}</li>" for file in plan["changes"]) + "</ul>"
                   if plan["new_id"] else "")
        risk = "danger" if action in ("trash", "delete") else ""
        checkbox_text = {
            "trash": "Move all editions and assets to Trash",
            "delete": "Permanently delete this article from Trash",
            "restore": "Restore this article to the catalog",
            "retire": "Retire all language editions",
            "reassign": "Replace the article ID and update applicable references",
        }
        edition_table = table(("Language", "Title", "Status"), plan["editions"])
        incoming_count = len(plan["incoming"])
        if not incoming_count:
            references = "<p>No incoming references detected.</p>"
        reference_details = section(f"Incoming references ({incoming_count})", references + incomplete, expanded=action == "reassign")
        assets_details = section(f"Assets ({len(plan['assets'])})", f"<p>{esc(assets)}</p>")
        publishing = section("Published copies", f"<p>Active managed publications · {esc(published)}</p>"
                             "<p>Republish managed sites or replace distributed exports to remove or apply source changes.</p>")
        effect = ("Applicable internal references will be updated. The original ID stays reserved."
                  if action == "reassign" else "Incoming references and published copies stay in place. The ID remains reserved.")
        if action == "delete":
            effect = "This removes the Trash entry. Earlier snapshots, backups, and published copies may still contain the article. The ID remains reserved."
        self.page(labels[action], f"""<div class="confirmation panel"><h1>{labels[action]}</h1>
<p>Article ID <strong>{esc(article_id)}</strong></p>
{alert(effect, 'warning' if risk else 'info')}
{edition_table}{changes}
<form method="post" action="/manage">{self.form_token()}{hidden("id", article_id)}{hidden("action", action)}
{hidden("signature", plan["signature"])}
{checkbox("confirm", checkbox_text[action], control_id="manage-confirm", risk=risk)}
<div class="actions"><button class="{risk}" type="submit">{labels[action]}</button>
<a class="button secondary" href="{'/trash' if action in ('restore', 'delete') else '/catalog'}">Cancel</a></div></form>
{reference_details}{assets_details}{publishing}</div>""")

    def manage_confirm(self, values):
        if values.get("confirm") != "yes":
            raise ValueError("Review and explicitly confirm this action.")
        with self.server.write_lock:
            action = values.get("action", "")
            article_id = apply_lifecycle(self.repo, values.get("id", ""), action, values.get("signature", ""))
        if action in ("restore", "reassign", "retire"):
            path = next(iter(sorted(self.repo.path("articles", article_id).glob("*.md"))))
            self.redirect(article_url(path))
        else:
            self.redirect("/trash")

    def diagnostics(self, _):
        result = diagram_status(smoke=self.command == "POST")
        fields = "".join(f"<dt>{esc(name)}</dt><dd><pre>{esc(value)}</pre></dd>" for name, value in result.items())
        self.page("Diagram diagnostics", f"""<h1>Diagram diagnostics</h1><dl>{fields}</dl>
<p>Windows uses Chrome in Program Files or the current user's installation. On macOS use Chrome in Applications.
Linux can use Chrome or Chromium on PATH. Install Node.js 22.12 or later and run npm ci with the KB Forge lockfile.</p>
<p>Persist local paths in the local settings file above using the keys node, chrome, and dependencies. Restart the workspace after changing them.</p>
<form method="post" action="/diagnostics">{self.form_token()}<button>Run offline rendering checks</button></form>""")
